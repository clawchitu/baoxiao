"""迁移：能重复执行（第二次「没有新的迁移」）、能回滚、和 app/db.py 的表定义没有偏差；关键约束和级联。"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app import cli, db, settlement
from app.cli import alembic_config

from .conftest import make_user, truncate_all
from .ledger_helpers import local_entry, uploaded
from .print_fixtures import invoice_pdf
from .test_settle import download, generated, set_header, unzip

ALL_TABLES = {
    "users",
    "password_links",
    "sessions",
    "login_failures",
    "trips",
    "entries",
    "car_trips",
    "attachments",
    "settings",
    "settlements",
    "download_links",
    "entry_tombstones",
    "month_labels",
}


def _tables() -> set[str]:
    with db.engine().connect() as conn:
        return set(sa.inspect(conn).get_table_names()) - {"alembic_version"}


def test_migrate_twice_then_no_new(db_url, capsys):
    # 先回到空库，cli migrate 跑两遍：第一次升级，第二次「没有新的迁移」（REVIEW.md 12.3 第 6 条）
    command.downgrade(alembic_config(), "base")
    assert _tables() == set()
    assert cli.main(["migrate"]) == 0
    assert "升级到 0007" in capsys.readouterr().out
    assert _tables() == ALL_TABLES
    assert cli.main(["migrate"]) == 0
    assert "没有新的迁移" in capsys.readouterr().out
    truncate_all()


def test_downgrade_and_upgrade_again(db_url):
    command.downgrade(alembic_config(), "base")
    assert _tables() == set()
    command.upgrade(alembic_config(), "head")
    assert _tables() == ALL_TABLES
    truncate_all()


def test_0007_keeps_old_archives(user_a):
    """PR-Y：升级前的存档原样能下（字节不变）、旧的免登录链接还能用；没有打印版；标「有改动」，重新生成就有。"""
    c = user_a.client
    set_header(c)
    uploaded(c, local_entry(c)["id"], invoice_pdf("26320000000000000001"), name="a.pdf")
    with pytest.MonkeyPatch.context() as mp:  # 0006 那一版：指纹是 v7；zip 里、存档里都没有打印版
        mp.setattr(settlement, "HASH_VERSION", 7)
        mp.setattr(settlement, "_make_print", lambda *a: {"failed": True})
        s = generated(c)
    with db.tx() as conn:
        conn.execute(sa.text("update settlements set totals = totals - 'print'"))
    old = download(c, s["id"]).content
    assert not [n for n in unzip(old) if "打印版" in n]
    link = c.post(f"/api/settlements/{s['id']}/link", json={"file": "zip"}).json()["url"]
    db.reset_engine()
    command.downgrade(alembic_config(), "0006")
    command.upgrade(alembic_config(), "head")
    d = c.get(f"/api/settlements/{s['id']}").json()
    assert d["totals"].get("print") is None
    assert d["changed"] is True and "pdf" not in [f["file"] for f in d["files"]]
    assert download(c, s["id"]).content == old
    assert c.get("/d/" + link.rsplit("/", 1)[-1]).content == old
    assert download(c, s["id"], "pdf").status_code == 404
    new = generated(c)
    assert new["version"] == 2 and "pdf" in [f["file"] for f in new["files"]]


def test_schema_matches_table_definitions(db_url):
    with db.engine().connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), db.metadata)
    assert diff == []


def test_no_ocr_no_source_no_toll_columns(db_url):
    insp = sa.inspect(db.engine())
    cols = {t: {c["name"] for c in insp.get_columns(t)} for t in ALL_TABLES}
    assert "ocr_enabled" not in cols["users"]
    assert "source" not in cols["entries"]
    assert not {"toll_amount", "toll_client"} & cols["car_trips"]
    assert "ocr_results" not in _tables()
    # 金额 numeric(12,2)、公里 numeric(8,1)、时间 timestamptz
    types = {c["name"]: c["type"] for c in insp.get_columns("entries")}
    for k in ("amt_transport", "amt_lodging", "amt_entertain", "amt_office"):
        assert (types[k].precision, types[k].scale) == (12, 2)
    km = {c["name"]: c["type"] for c in insp.get_columns("car_trips")}
    assert (km["km"].precision, km["km"].scale) == (8, 1)
    assert (km["amap_oneway_km"].precision, km["amap_oneway_km"].scale) == (8, 1)
    for t in ALL_TABLES:
        for c in insp.get_columns(t):
            if isinstance(c["type"], sa.DateTime):
                assert c["type"].timezone, f"{t}.{c['name']} 不是 timestamptz"
    # 所有业务表带 user_id
    for t in ALL_TABLES - {"users", "login_failures", "settings"}:
        assert "user_id" in cols[t], t


def test_settings_seed(clean_db):
    with db.tx() as conn:
        assert (
            conn.execute(sa.select(db.settings.c.value).where(db.settings.c.key == "car_rate_per_km")).scalar() == "1.5"
        )


# ---------------------------------------------------------------------------
# 约束和级联（后面 PR 的接口靠它们兜底）

T0 = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)


def _trip(conn, user_id, **kw):
    tid = uuid.uuid4()
    conn.execute(
        sa.insert(db.trips).values(
            id=tid,
            user_id=user_id,
            region=kw.get("region", "测试地点"),
            start_date=dt.date(2026, 11, 3),
            end_date=dt.date(2026, 11, 5),
        )
    )
    return tid


def _entry(conn, user_id, trip_id=None, **kw):
    eid = uuid.uuid4()
    values = dict(
        id=eid, user_id=user_id, mode="trip" if trip_id else "local", trip_id=trip_id, date=dt.date(2026, 11, 3)
    )
    if not trip_id:
        values["client"] = "测试客户"
    values.update(kw)
    conn.execute(sa.insert(db.entries).values(**values))
    return eid


def _car_trip(conn, user_id, trip_id=None):
    cid = uuid.uuid4()
    conn.execute(
        sa.insert(db.car_trips).values(
            id=cid,
            user_id=user_id,
            trip_id=trip_id,
            start_date=dt.date(2026, 11, 3),
            end_date=dt.date(2026, 11, 3),
            origin="甲地",
            destination="乙地",
            km=Decimal("120.5"),
        )
    )
    return cid


def _attachment(conn, user_id, entry_id=None, car_trip_id=None, kind="invoice"):
    conn.execute(
        sa.insert(db.attachments).values(
            id=uuid.uuid4(),
            user_id=user_id,
            entry_id=entry_id,
            car_trip_id=car_trip_id,
            kind=kind,
            mime="image/jpeg",
            size=10,
            sha256="0" * 64,
            storage_key=f"u/{user_id}/{uuid.uuid4()}.jpg",
        )
    )


def _count(conn, table) -> int:
    return conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()


def test_entry_amount_constraints(clean_db):
    a = make_user("13800000001", "测试甲")
    with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
        _entry(conn, a, amt_transport=Decimal("-1"), amt_lodging=Decimal("5"))
    with db.tx() as conn:
        _entry(conn, a, amt_office=Decimal("0.01"))
        _entry(conn, a)  # 4 项全 0 = 待补，能存（迁移 0002）
        assert sorted(conn.execute(sa.select(db.entries.c.amt_office)).scalars()) == [Decimal("0"), Decimal("0.01")]


def test_entry_mode_fields(clean_db):
    a = make_user("13800000001", "测试甲")
    with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
        conn.execute(
            sa.insert(db.entries).values(id=uuid.uuid4(), user_id=a, mode="trip", date=T0.date(), amt_office=1)
        )
    with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
        conn.execute(
            sa.insert(db.entries).values(
                id=uuid.uuid4(), user_id=a, mode="local", client="  ", date=T0.date(), amt_office=1
            )
        )


def test_cannot_attach_to_other_users_rows(clean_db):
    # 组合外键 (user_id, 父表 id)：乙的记账挂不到甲的行程上，乙的附件挂不到甲的记账上
    a = make_user("13800000001", "测试甲")
    b = make_user("13800000002", "测试乙")
    with db.tx() as conn:
        trip_a = _trip(conn, a)
        entry_a = _entry(conn, a, trip_a, amt_lodging=Decimal("100"))
        car_a = _car_trip(conn, a)
    for fn in (
        lambda c: _entry(c, b, trip_a, amt_lodging=Decimal("1")),
        lambda c: _entry(c, b, car_trip_id=car_a, amt_transport=Decimal("1")),
        lambda c: _car_trip(c, b, trip_a),
        lambda c: _attachment(c, b, entry_id=entry_a),
        lambda c: _attachment(c, b, car_trip_id=car_a, kind="nav"),
    ):
        with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
            fn(conn)


def test_attachment_exactly_one_owner_and_kind(clean_db):
    a = make_user("13800000001", "测试甲")
    with db.tx() as conn:
        e = _entry(conn, a, amt_office=Decimal("1"))
        c = _car_trip(conn, a)
    for kw in (
        dict(),
        dict(entry_id=e, car_trip_id=c),
        dict(entry_id=e, kind="nav"),
        dict(car_trip_id=c, kind="invoice"),
    ):
        with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
            _attachment(conn, a, **kw)


def test_delete_trip_cascades(clean_db):
    # 删除行程：记账、车补、过路费记账、附件、导航截图一起删（plan.md L6-6、L6-10）
    a = make_user("13800000001", "测试甲")
    with db.tx() as conn:
        t = _trip(conn, a)
        e = _entry(conn, a, t, amt_lodging=Decimal("100"))
        _attachment(conn, a, entry_id=e)
        c = _car_trip(conn, a, t)
        toll = _entry(conn, a, t, car_trip_id=c, amt_transport=Decimal("30"))
        _attachment(conn, a, entry_id=toll)
        _attachment(conn, a, car_trip_id=c, kind="nav")
        other = _entry(conn, a, amt_office=Decimal("5"))  # 本地费用，不受影响
        _attachment(conn, a, entry_id=other)
    with db.tx() as conn:
        conn.execute(sa.delete(db.trips).where(db.trips.c.id == t))
        assert _count(conn, db.entries) == 1
        assert _count(conn, db.car_trips) == 0
        assert _count(conn, db.attachments) == 1


def test_delete_car_trip_deletes_toll_entry(clean_db):
    a = make_user("13800000001", "测试甲")
    with db.tx() as conn:
        c = _car_trip(conn, a)
        _entry(conn, a, car_trip_id=c, amt_transport=Decimal("30"))
        conn.execute(sa.delete(db.car_trips).where(db.car_trips.c.id == c))
        assert _count(conn, db.entries) == 0


def test_settlement_version_unique(clean_db):
    a = make_user("13800000001", "测试甲")
    row = dict(
        user_id=a,
        month="2026-11",
        version=1,
        header_snapshot={},
        car_rate=Decimal("1.5"),
        rows_snapshot=[],
        totals={},
        data_hash="x",
        zip_key="k",
        xlsx_keys=["a.xlsx", "a_2.xlsx"],
    )
    with db.tx() as conn:
        conn.execute(sa.insert(db.settlements).values(id=uuid.uuid4(), **row))
    with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
        conn.execute(sa.insert(db.settlements).values(id=uuid.uuid4(), **row))
    with pytest.raises(sa.exc.IntegrityError), db.tx() as conn:
        conn.execute(sa.insert(db.settlements).values(id=uuid.uuid4(), **{**row, "version": 2, "month": "2026-13"}))


def test_0004_downgrade_and_upgrade_keep_amounts(db_url):
    """迁移 0004（PR-N）：已有记账一律手填模式、金额不变；降回 0003 先删掉没传完的附件、按已存好的重算金额，
    再删掉新列；再升回来照旧。"""
    truncate_all()
    a = make_user("13800000001", "测试甲")
    with db.tx() as conn:
        manual = _entry(conn, a, amt_lodging=Decimal("285.15"))
        _attachment(conn, a, entry_id=manual)
        summed = _entry(conn, a, amount_mode="attachments", amt_transport=Decimal("1557"))
        conn.execute(
            sa.insert(db.attachments).values(
                id=uuid.uuid4(),
                user_id=a,
                entry_id=summed,
                kind="invoice",
                mime="application/pdf",
                size=1,
                sha256="0" * 64,
                storage_key="k1",
                category="amt_transport",
                amount=Decimal("1557"),
                amount_source="parsed",
            )
        )
        # 约束：有金额必须有类别和来源；金额 > 0；导航截图不记金额
        for bad in (
            dict(category=None, amount=Decimal("1"), amount_source="manual"),
            dict(category="amt_office", amount=Decimal("1"), amount_source=None),
            dict(category="amt_office", amount=Decimal("0"), amount_source="manual"),
            dict(category="amt_food", amount=None, amount_source=None),
        ):
            with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
                conn.execute(
                    sa.insert(db.attachments).values(
                        id=uuid.uuid4(),
                        user_id=a,
                        entry_id=manual,
                        kind="invoice",
                        mime="image/jpeg",
                        size=1,
                        sha256="0" * 64,
                        storage_key=str(uuid.uuid4()),
                        **bad,
                    )
                )
        # 还没传完的附件（uploading，没有文件）：登记时的 100 已经算进 amt_transport；没有文件的 stored 行不许有
        conn.execute(
            sa.insert(db.attachments).values(
                id=uuid.uuid4(),
                user_id=a,
                entry_id=summed,
                kind="invoice",
                status="uploading",
                category="amt_transport",
                amount=Decimal("100"),
                amount_source="manual",
            )
        )
        conn.execute(
            sa.update(db.entries)
            .where(db.entries.c.id == summed)
            .values(amt_transport=Decimal("1657"), uploading_count=1)
        )
        with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
            conn.execute(sa.insert(db.attachments).values(id=uuid.uuid4(), user_id=a, entry_id=manual, kind="other"))

    def amounts() -> dict:
        with db.engine().connect() as conn:
            rows = conn.execute(sa.text("SELECT id, amt_transport, amt_lodging FROM entries")).all()
        return {r.id: (r.amt_transport, r.amt_lodging) for r in rows}

    assert amounts()[summed] == (Decimal("1657.00"), Decimal("0.00"))
    command.downgrade(alembic_config(), "0003")
    cols = {c["name"] for c in sa.inspect(db.engine()).get_columns("attachments")}
    assert not {"category", "amount", "amount_source"} & cols
    assert "amount_mode" not in {c["name"] for c in sa.inspect(db.engine()).get_columns("entries")}
    # 降级：没传完的那张删掉，这笔按已存好的附件重算（1557），手填的不动
    before = amounts()
    assert before == {manual: (Decimal("0.00"), Decimal("285.15")), summed: (Decimal("1557.00"), Decimal("0.00"))}
    with db.engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM attachments")).scalar_one() == 2
    command.upgrade(alembic_config(), "head")
    assert amounts() == before
    with db.tx() as conn:
        modes = set(conn.execute(sa.select(db.entries.c.amount_mode)).scalars())
        assert modes == {"manual"}
        diff = compare_metadata(MigrationContext.configure(conn), db.metadata)
    assert diff == []
    truncate_all()
