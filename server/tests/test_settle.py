"""结算：预览、生成存档、历史、下载、免登录链接（plan.md PR10、PR11；L6-5、L6-12、L6-13、D3、D8、Q2、Q3）。

端到端（plan.md 3.3 第 4 条）：真 Postgres + 真存储目录，经接口录数据 → 生成 → 解开 zip →
xlsx 和直接调 `fill_xlsx` 的结果逐字节一致、docx 和 `fill_car_docx` 一致、附件的数量 / 文件夹 / 文件名 / sha256
和上传的一致。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import quote

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import db, rules, settlement
from app.export import package, templates
from app.export.docx import fill_car_docx
from app.export.xlsx import fill_xlsx
from app.main import app

from .conftest import CSRF, ORIGIN, assert_cross_user_404, new_client
from .ledger_helpers import (
    JPEG,
    OFD,
    PDF,
    PNG,
    local_entry,
    new_car_trip,
    new_trip,
    trip_entry,
    upload_nav,
    uploaded,
)

MONTH = "2026-11"
HEADER = {"name": "测试甲", "dept": "测试部", "title": "工程师", "phone_display": "13800000001"}


def set_header(c: TestClient, **kw) -> None:
    r = c.put("/api/me/header", json={**HEADER, **kw})
    assert r.status_code == 200, r.text


def gen(c: TestClient, month: str = MONTH, remark: str = "", sid: str | None = None):
    return c.post(f"/api/settle/{month}/generate", json={"id": sid or str(uuid.uuid4()), "remark": remark})


def generated(c: TestClient, month: str = MONTH, remark: str = "") -> dict:
    r = gen(c, month, remark)
    assert r.status_code == 201, r.text
    return r.json()


def download(c: TestClient, sid: str, file: str = "zip"):
    return c.get(f"/api/settlements/{sid}/download", params={"file": file})


def img(tag: str, size: int = 64) -> bytes:
    """内容各不相同的 JPEG（文件头合法，sha256 各异）。"""
    return JPEG + tag.encode() + b"\x00" * size


def scenario(c: TestClient, clock=None) -> dict:
    """一个月该有的都来一遍：跨月行程（出发月 / 返回月都有账）、同月无记账但过夜（boss 口径补一行）、
    本地同客户同天合并、地区里有文件名非法字符、发票 / 其他凭证 / PDF、车补带过路费（过路费记账上也有发票）
    和导航截图。返回上传的附件。传了 clock 时每录一条走 1 秒：行按录入先后排（黄总 12/4），先后要分得清。"""

    def tick(x):
        if clock is not None:
            clock.advance(seconds=1)
        return x

    set_header(c)
    cross = tick(new_trip(c, region="苏州工业园", start="2026-10-30", end="2026-11-02"))
    tick(trip_entry(c, cross["id"], date="2026-10-30", amt_transport="300"))
    e_cross = tick(trip_entry(c, cross["id"], date="2026-11-02", amt_transport="128.00", description="返程高铁"))
    gy = tick(new_trip(c, region='贵阳/保利:"香槟"', start="2026-11-10", end="2026-11-13"))
    e_gy1 = tick(trip_entry(c, gy["id"], date="2026-11-10", amt_transport="680", amt_lodging="360", description="售后"))
    e_gy2 = tick(trip_entry(c, gy["id"], date="2026-11-11", amt_entertain="420.55", amt_office="0.45"))
    tick(new_trip(c, region="常州", start="2026-11-20", end="2026-11-22"))  # 一笔没记，过了 2 晚
    l1 = tick(local_entry(c, client="无锡XX公司", date="2026-11-05", amt_entertain="680", description="客户晚餐"))
    tick(local_entry(c, client=" 无锡XX公司", date="2026-11-05", amt_lodging="0.10"))
    files = {
        "cross_inv": (e_cross["id"], img("a"), "invoice"),
        "gy1_inv1": (e_gy1["id"], img("b"), "invoice"),
        "gy1_other": (e_gy1["id"], img("c"), "other"),
        "gy1_inv2": (e_gy1["id"], PDF + b"%gy1", "invoice"),
        "gy2_inv": (e_gy2["id"], img("d"), "invoice"),
        "l1_inv": (l1["id"], img("e"), "invoice"),
    }
    for _, (eid, data, kind) in files.items():
        if clock is not None:
            clock.advance(seconds=1)  # 假时钟不走：同一笔里附件的先后按建立时间排
        uploaded(c, eid, data, kind)
    car1 = new_car_trip(c, start_date="2026-11-24", end_date="2026-11-25", toll_amount="35", km="279")
    car2 = new_car_trip(
        c, start_date="2026-11-17", end_date="2026-11-17", origin="无锡", destination="常州", km="112", round_trip=False
    )
    uploaded(c, car1["toll"]["entry_id"], img("toll"), "invoice")
    files["toll_inv"] = (car1["toll"]["entry_id"], img("toll"), "invoice")
    for cid, tag in ((car1["id"], b"n1"), (car2["id"], b"n2")):
        r = upload_nav(c, cid, PNG + tag)
        assert r.status_code == 201, r.text
    files["nav1"] = (car1["id"], PNG + b"n1", "nav")
    files["nav2"] = (car2["id"], PNG + b"n2", "nav")
    return files


def rules_input(user_id, month=MONTH):
    """不经过结算模块，直接从库里取数交给 PR3 的 build_rows / PR4 的车补（独立的一份）。"""
    with db.tx() as conn:
        trips = [
            rules.Trip(
                id=str(t.id), region=t.region, start_date=t.start_date, end_date=t.end_date, created_at=t.created_at
            )
            for t in conn.execute(db.trips.select().where(db.trips.c.user_id == user_id))
        ]
        entries = [
            rules.Entry(
                id=str(e.id),
                mode=e.mode,
                date=e.date,
                created_at=e.created_at,
                trip_id=str(e.trip_id) if e.trip_id else None,
                client=e.client,
                amt_transport=e.amt_transport,
                amt_lodging=e.amt_lodging,
                amt_entertain=e.amt_entertain,
                amt_office=e.amt_office,
                description=e.description,
            )
            for e in conn.execute(db.entries.select().where(db.entries.c.user_id == user_id))
        ]
        atts = [
            rules.Attachment(id=str(a.id), kind=a.kind, entry_id=str(a.entry_id) if a.entry_id else None)
            for a in conn.execute(db.attachments.select().where(db.attachments.c.user_id == user_id))
        ]
        cars = [
            rules.CarTrip(
                c.start_date, c.end_date, c.origin, c.destination, c.km, c.round_trip, c.work_content, c.remark
            )
            for c in conn.execute(
                db.car_trips.select()
                .where(db.car_trips.c.user_id == user_id, db.car_trips.c.end_date >= rules_month_start(month))
                .order_by(db.car_trips.c.start_date, db.car_trips.c.created_at, db.car_trips.c.id)
            )
            if rules.month_of(c.end_date) == month
        ]
    return trips, entries, atts, cars


def rules_month_start(month):
    import datetime as dt

    return dt.date(int(month[:4]), int(month[5:]), 1)


def unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        return {i.filename: zf.read(i) for i in zf.infolist()}


# ---------------------------------------------------------------------------
# 端到端


def test_generate_end_to_end_matches_direct_export(user_a, fake_clock):
    c = user_a.client
    files = scenario(c, fake_clock)

    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["can_generate"] and p["problems"] == []
    assert p["outputs"] == {"xlsx": True, "docx": True}
    # 按录入先后（黄总 12/4，推翻 D1）：苏州（跨月，返回月有账）、贵阳、常州（只含补贴，看行程录入）、
    # 无锡XX公司（本地合并）、车补过路费（本地，客户=终点，最后录的）
    assert [r["region"] for r in p["rows"]] == ["苏州工业园", '贵阳/保利:"香槟"', "常州", "无锡XX公司", "上海"]
    assert p["totals"]["subsidy"] == "640.00"  # 3 晚 + 3 晚 + 2 晚
    assert p["totals"]["invoice_count"] == 6
    assert p["totals"]["other_count"] == 1
    assert p["totals"]["nav_count"] == 2
    assert p["car"]["rows"][0]["time"] == "11.17" and p["totals"]["km_total"] == "391"
    assert p["totals"]["car_amount"] == "586.50"
    lines = {x["region"]: x for x in p["subsidies"]}
    assert lines["苏州工业园"]["cross_month"] is True and lines["苏州工业园"]["nights"] == 3
    assert lines["常州"]["subsidy_only"] is True
    assert p["overflow"] is None and p["latest"] is None and p["remark_default"] == ""

    s = generated(c, remark="贵阳机票上个月已报完")
    assert s["version"] == 1 and s["changed"] is False
    assert [f["file"] for f in s["files"]] == ["zip", "xlsx", "docx", "pdf"]
    z = unzip(download(c, s["id"]).content)

    # xlsx、docx 和直接调 fill_xlsx / fill_car_docx 的结果逐字节一致（today = 生成当天，上海时区）
    trips, entries, atts, cars = rules_input(user_a.id)
    sheets = rules.build_sheets(MONTH, trips, entries, atts, policy="boss")
    assert len(sheets) == 1
    today = fake_clock().date()
    xheader = rules.Header("测试甲", "测试部", "贵阳机票上个月已报完")
    want_x = fill_xlsx(templates.xlsx_template(), sheets[0], xheader, today)
    assert z["科希家报销单_2026-11.xlsx"] == want_x
    cheader = rules.CarHeader("测试甲", "测试部", "工程师", "13800000001")
    want_d = fill_car_docx(templates.docx_template(), cheader, cars, Decimal("1.5"), today)
    assert z["车补报销单_2026-11.docx"] == want_d
    # 单独下载的 xlsx、docx 和 zip 里的是同一份
    assert download(c, s["id"], "xlsx").content == want_x
    assert download(c, s["id"], "docx").content == want_d

    # 附件：数量、文件夹、文件名（D3）、sha256；编号跟着报销单的行走（PR-N，对齐样例），文件夹条目总是有
    got = {k: hashlib.sha256(v).hexdigest() for k, v in z.items() if "/" in k}
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    want = {
        "发票/": sha(b""),
        "其他凭证/": sha(b""),
        "导航截图/": sha(b""),
        "发票/01_苏州工业园_2026-11-02_1.jpg": sha(files["cross_inv"][1]),
        # PR-T：贵阳行程里 11.11 那笔没写摘要，在行程名那行（报销单上在前），「11.10 售后」那笔在下面一行
        "发票/02_贵阳_保利__香槟__2026-11-11_1.jpg": sha(files["gy2_inv"][1]),
        "发票/03_贵阳_保利__香槟__2026-11-10_1.jpg": sha(files["gy1_inv1"][1]),
        "发票/04_贵阳_保利__香槟__2026-11-10_3.pdf": sha(files["gy1_inv2"][1]),
        "发票/05_无锡XX公司_2026-11-05_1.jpg": sha(files["l1_inv"][1]),
        "发票/06_上海_2026-11-25_1.jpg": sha(files["toll_inv"][1]),
        "其他凭证/01_贵阳_保利__香槟__2026-11-10_2.jpg": sha(files["gy1_other"][1]),
        "导航截图/01_无锡-常州_2026-11-17.png": sha(files["nav2"][1]),
        "导航截图/02_无锡-上海_2026-11-24.png": sha(files["nav1"][1]),
    }
    assert got == want
    # zip 里的先后：报销单、车补单、文件夹条目，再按报销单的行逐笔、笔内按上传先后（发票和凭证一起数）
    assert list(z) == [
        "科希家报销单_2026-11.xlsx",
        "车补报销单_2026-11.docx",
        "发票打印版_2026-11.pdf",
        "发票/",
        "其他凭证/",
        "导航截图/",
        "发票/01_苏州工业园_2026-11-02_1.jpg",
        "发票/02_贵阳_保利__香槟__2026-11-11_1.jpg",
        "发票/03_贵阳_保利__香槟__2026-11-10_1.jpg",
        "其他凭证/01_贵阳_保利__香槟__2026-11-10_2.jpg",
        "发票/04_贵阳_保利__香槟__2026-11-10_3.pdf",
        "发票/05_无锡XX公司_2026-11-05_1.jpg",
        "发票/06_上海_2026-11-25_1.jpg",
        "导航截图/01_无锡-常州_2026-11-17.png",
        "导航截图/02_无锡-上海_2026-11-24.png",
    ]
    # 只存储不压缩
    with zipfile.ZipFile(io.BytesIO(download(c, s["id"]).content)) as zf:
        assert {i.compress_type for i in zf.infolist()} == {zipfile.ZIP_STORED}

    # 存档里记下了表头快照、标准、行快照、合计
    with db.tx() as conn:
        row = conn.execute(sa.select(db.settlements)).one()
    assert row.header_snapshot == {**HEADER, "office_label": "办公费"}  # PR-O：当时的「办公费」列名也记下
    assert row.car_rate == Decimal("1.50")
    assert row.totals["total"] == p["totals"]["total"] and row.totals["car_amount"] == "586.50"
    assert len(row.rows_snapshot["rows"]) == 5 and len(row.rows_snapshot["car"]) == 2
    assert row.remark == "贵阳机票上个月已报完"

    # D8：下次预览默认带出这一版的备注
    assert c.get(f"/api/settle/{MONTH}/preview").json()["remark_default"] == "贵阳机票上个月已报完"


def test_overflow_splits_into_two_sheets_all_in_zip(user_a, fake_clock):
    c = user_a.client
    set_header(c)
    for d in range(1, 24):  # 23 个客户 × 1 天 = 23 行
        e = local_entry(c, client=f"客户{d:02d}", date=f"2026-11-{d:02d}", amt_office="1")
        uploaded(c, e["id"], img(f"x{d}"))
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["totals"]["row_count"] == 23 and p["totals"]["sheet_count"] == 2
    assert p["overflow"] == "本月共 23 行，会拆成 2 张（每张最多 21 行）"
    assert [x["row_count"] for x in p["sheets"]] == [21, 2]
    assert [x["invoice_count"] for x in p["sheets"]] == [21, 2]
    s = generated(c)
    assert [f["file"] for f in s["files"]] == ["zip", "xlsx", "xlsx2", "pdf"]
    z = unzip(download(c, s["id"]).content)
    trips, entries, atts, _ = rules_input(user_a.id)
    sheets = rules.build_sheets(MONTH, trips, entries, atts)
    today = fake_clock().date()
    h = rules.Header("测试甲", "测试部", "")
    assert z["科希家报销单_2026-11.xlsx"] == fill_xlsx(templates.xlsx_template(), sheets[0], h, today)
    assert z["科希家报销单_2026-11_2.xlsx"] == fill_xlsx(templates.xlsx_template(), sheets[1], h, today)
    assert download(c, s["id"], "xlsx2").content == z["科希家报销单_2026-11_2.xlsx"]
    # 超过 21 行那部分的发票也都在包里（都在第 2 张表上）
    assert len([k for k in z if k.startswith("发票/") and k != "发票/"]) == 23 and "发票/" in z
    with db.tx() as conn:
        assert conn.execute(sa.select(db.settlements.c.overflow)).scalar_one() is True


# ---------------------------------------------------------------------------
# 有改动、重新生成、旧版字节不变（Q2、L6-13）


def test_archive_from_big_car_form_version_shows_changed(user_a, monkeypatch):
    """车补单调大那一版（v5）生成的存档：账没动也显示「有改动」，重新生成后不再显示（PR-Z）。"""
    c = user_a.client
    scenario(c)
    with monkeypatch.context() as mp:
        mp.setattr(settlement, "HASH_VERSION", 5)
        old = generated(c)
        assert old["changed"] is False
    assert c.get(f"/api/settlements/{old['id']}").json()["changed"] is True
    assert c.get("/api/settlements").json()["months"][0]["latest"]["changed"] is True
    assert generated(c)["changed"] is False
    assert c.get("/api/settlements").json()["months"][0]["latest"]["changed"] is False


def test_edit_marks_changed_old_version_unchanged_regenerate_v2(user_a, admin):
    c = user_a.client
    scenario(c)
    v1 = generated(c)
    old_zip = download(c, v1["id"]).content
    old_xlsx = download(c, v1["id"], "xlsx").content
    assert c.get("/api/settlements").json()["months"][0]["latest"]["changed"] is False

    # 改一笔账 → 有改动
    e = c.get("/api/entries", params={"month": MONTH}).json()["local_groups"][0]["entries"][0]
    body = {k: e[k] for k in ("mode", "client", "date", "description")} | {
        "amt_transport": "",
        "amt_lodging": "",
        "amt_entertain": "999",
        "amt_office": "",
        "amount_mode": "manual",
    }
    assert c.put(f"/api/entries/{e['id']}", json=body).status_code == 200, e
    h = c.get("/api/settlements").json()["months"]
    assert h[0]["month"] == MONTH and h[0]["latest"]["changed"] is True
    assert c.get(f"/api/settlements/{v1['id']}").json()["changed"] is True
    # 旧版照样能下，字节不变
    assert download(c, v1["id"]).content == old_zip
    assert download(c, v1["id"], "xlsx").content == old_xlsx

    # 管理员改车补标准：重新生成按新标准算（L6-13），旧存档里的标准不动
    assert admin.client.put("/api/settings/car-rate", json={"rate": "2"}).status_code == 200
    assert c.get(f"/api/settle/{MONTH}/versions").json()["current_rate"] == "2"
    v2 = generated(c)
    assert v2["version"] == 2 and v2["changed"] is False and v2["car_rate"] == "2"
    assert v2["car_amount"] == "782.00"
    vs = c.get(f"/api/settle/{MONTH}/versions").json()["versions"]
    assert [(v["version"], v["changed"]) for v in vs] == [(2, False), (1, True)]
    assert vs[1]["car_rate"] == "1.5"
    assert download(c, v1["id"]).content == old_zip
    h = c.get("/api/settlements").json()["months"]
    assert h[0]["version_count"] == 2 and h[0]["latest"]["id"] == v2["id"]


def test_rate_change_does_not_mark_months_without_car_as_changed(user_a, admin):
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c)
    assert admin.client.put("/api/settings/car-rate", json={"rate": "2"}).status_code == 200
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is False


def test_attachment_kind_switch_marks_changed(user_a):
    c = user_a.client
    set_header(c)
    e = local_entry(c)
    att = uploaded(c, e["id"])
    s = generated(c)
    assert c.patch(f"/api/attachments/{att['id']}", json={"kind": "other"}).status_code == 200
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is True


# ---------------------------------------------------------------------------
# L6-5、L6-12


def test_only_car(user_a):
    c = user_a.client
    set_header(c)
    new_car_trip(c)
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["outputs"] == {"xlsx": False, "docx": True} and p["can_generate"]
    s = generated(c)
    assert [f["file"] for f in s["files"]] == ["zip", "docx"]
    # 文件夹条目照原版：发票 / 其他凭证总是有（空的），有车补再加导航截图
    assert set(unzip(download(c, s["id"]).content)) == {"车补报销单_2026-11.docx", "发票/", "其他凭证/", "导航截图/"}
    assert download(c, s["id"], "xlsx").status_code == 404


def test_only_main(user_a):
    c = user_a.client
    set_header(c, title="", phone_display="")  # 没有车补时职务、电话不用填
    local_entry(c)
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["outputs"] == {"xlsx": True, "docx": False} and p["can_generate"] and p["car"] is None
    s = generated(c)
    assert [f["file"] for f in s["files"]] == ["zip", "xlsx"]
    assert set(unzip(download(c, s["id"]).content)) == {"科希家报销单_2026-11.xlsx", "发票/", "其他凭证/"}
    assert download(c, s["id"], "docx").status_code == 404


def test_nothing_refused(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c, date="2026-10-05")  # 别的月份的账不算
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["can_generate"] is False and p["problems"][0]["message"] == "该月没有消费记录"
    r = gen(c)
    assert r.status_code == 422 and r.json()["message"] == "该月没有消费记录"
    assert c.get("/api/settlements").json() == {"months": [], "current_rate": "1.5"}


def test_same_month_trip_without_entries_alone_generates(user_a):
    """同月过夜行程一笔没记：boss 口径补一行「出差补贴」，能生成主报销单。"""
    c = user_a.client
    set_header(c)
    new_trip(c, region="常州", start="2026-11-20", end="2026-11-22")
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert [r["summary"] for r in p["rows"]] == ["出差补贴"] and p["totals"]["total"] == "160.00"
    assert gen(c).status_code == 201


def test_header_missing_blocks(user_a, files_dir):
    c = user_a.client
    set_header(c, name="", dept="")
    local_entry(c)
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert not p["can_generate"]
    assert p["problems"] == [
        {
            "code": "header_main",
            "message": "姓名、部门没填，不能生成报销单，请先到「我的」里填",
            "fields": ["name", "dept"],
        }
    ]
    r = gen(c)
    assert r.status_code == 422 and r.json()["problems"] == p["problems"]

    set_header(c, title="", phone_display="")
    new_car_trip(c)
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert [x["code"] for x in p["problems"]] == ["header_car"]
    assert p["problems"][0]["fields"] == ["title", "phone_display"]
    assert gen(c).status_code == 422
    # 拦下的生成不留任何文件、不留存档
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.settlements)).scalar_one() == 0
    assert not [p for p in files_dir.rglob("*") if p.is_file() and p.suffix in (".xlsx", ".docx", ".zip")]


def test_remark_too_long(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c)
    r = gen(c, remark="字" * 101)
    assert r.status_code == 422 and r.json()["fields"] == ["remark"]


def test_bad_month(user_a):
    for m in ("2026-13", "26-11", "abc"):
        assert user_a.client.get(f"/api/settle/{m}/preview").status_code == 422


# ---------------------------------------------------------------------------
# 防连点、并发


def test_same_id_twice_one_version(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c)
    sid = str(uuid.uuid4())
    r1 = gen(c, sid=sid)
    r2 = gen(c, sid=sid)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"] == sid and r2.json()["version"] == 1
    # 同一个 id 拿去生成别的月份：冲突，不出新版本
    local_entry(c, date="2026-10-05")
    assert gen(c, "2026-10", sid=sid).status_code == 409
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.settlements)).scalar_one() == 1


def test_concurrent_generate_only_one_version(user_a, monkeypatch, files_dir):
    """第一个请求正在打包时第二个请求到了（不同的 id，比如两个标签页）：第二个直接返回「正在生成」，只出一版。"""
    c = user_a.client
    set_header(c)
    e = local_entry(c)
    uploaded(c, e["id"])
    inside = threading.Event()
    release = threading.Event()
    real = package.write_zip

    def slow(*a, **kw):
        inside.set()
        assert release.wait(10)
        return real(*a, **kw)

    monkeypatch.setattr(package, "write_zip", slow)
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False, cookies=c.cookies)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(gen, raw)
        assert inside.wait(10)
        second = gen(raw)
        release.set()
        first = first.result()
    assert first.status_code == 201, first.text
    assert second.status_code == 409 and second.json()["error"] == "busy"
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.settlements)).scalar_one() == 1
    # 拿不到锁的那次没留下任何文件：存储里只有 1 份 zip、1 份 xlsx
    kept = [p for p in files_dir.rglob("*") if p.is_file() and p.suffix in (".xlsx", ".zip")]
    assert len(kept) == 2


def test_many_concurrent_generates_versions_unique(user_a):
    """一起点很多次（不同 id）：要么成功、要么 409，不 500；成功的版本号连续不重复。"""
    c = user_a.client
    set_header(c)
    local_entry(c)
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False, cookies=c.cookies)
    with ThreadPoolExecutor(6) as pool:
        rs = list(pool.map(lambda _: gen(raw), range(6)))
    assert {r.status_code for r in rs} <= {201, 409}
    ok = sorted(r.json()["version"] for r in rs if r.status_code == 201)
    assert ok == list(range(1, len(ok) + 1)) and ok


def test_failure_midway_leaves_no_files(user_a, monkeypatch, files_dir):
    c = user_a.client
    set_header(c)
    e = local_entry(c)
    uploaded(c, e["id"])

    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(package, "write_zip", boom)
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False, cookies=c.cookies)
    assert gen(raw).status_code == 500
    assert not [p for p in files_dir.rglob("*") if p.is_file() and p.suffix in (".xlsx", ".docx", ".zip")]
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.settlements)).scalar_one() == 0


def _artifacts(files_dir) -> list:
    return [p for p in files_dir.rglob("*") if p.is_file() and p.suffix in (".xlsx", ".docx", ".zip")]


def test_commit_error_after_server_committed_keeps_files(user_a, monkeypatch, files_dir):
    """提交时连接断了、服务端其实已经提交（PR #8 Opus 建议 1）：存档行在库里，文件不能删；
    再点（同一个 id）拿回这一版。"""
    c = user_a.client
    set_header(c)
    e = local_entry(c)
    uploaded(c, e["id"])
    real = settlement.snapshot_tx

    @contextlib.contextmanager
    def commit_then_lose_connection():
        with real() as conn:
            yield conn
        raise sa.exc.OperationalError("COMMIT", {}, Exception("server closed the connection unexpectedly"))

    monkeypatch.setattr(settlement, "snapshot_tx", commit_then_lose_connection)
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False, cookies=c.cookies)
    sid = str(uuid.uuid4())
    assert gen(raw, sid=sid).status_code == 500
    monkeypatch.setattr(settlement, "snapshot_tx", real)
    assert len(_artifacts(files_dir)) == 2  # xlsx、zip 都还在
    again = gen(c, sid=sid)
    assert again.status_code == 200 and again.json()["version"] == 1
    assert c.get(f"/api/settlements/{sid}/download").status_code == 200
    assert c.get(f"/api/settlements/{sid}/download?file=xlsx").status_code == 200


def test_failure_and_db_unreachable_keeps_files(user_a, monkeypatch, files_dir):
    """生成失败后连核对存档行都查不了：一个文件都不删（孤儿文件只占空间，删错了是丢存档）。"""
    c = user_a.client
    set_header(c)
    e = local_entry(c)
    uploaded(c, e["id"])

    def broken_tx():
        raise sa.exc.OperationalError("SELECT", {}, Exception("connection refused"))

    def boom(*a, **kw):
        monkeypatch.setattr(db, "tx", broken_tx)
        raise OSError("disk full")

    monkeypatch.setattr(package, "write_zip", boom)
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False, cookies=c.cookies)
    assert gen(raw).status_code == 500
    monkeypatch.undo()
    assert [p.suffix for p in _artifacts(files_dir)] == [".xlsx"]


# ---------------------------------------------------------------------------
# 下载、免登录链接、隔离


def test_content_disposition_rfc5987(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c)
    new_car_trip(c)
    s = generated(c)
    for file, name, ascii_name, media in (
        ("zip", "报销包_2026-11.zip", "baoxiao_2026-11.zip", "application/zip"),
        ("xlsx", "科希家报销单_2026-11.xlsx", "baoxiaodan_2026-11.xlsx", settlement.MEDIA["xlsx"]),
        ("docx", "车补报销单_2026-11.docx", "chebu_2026-11.docx", settlement.MEDIA["docx"]),
    ):
        r = download(c, s["id"], file)
        assert r.status_code == 200
        assert r.headers["content-disposition"] == (
            f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
        )
        assert r.headers["content-type"].startswith(media)
        assert r.headers["cache-control"] == "private, no-store"
        assert int(r.headers["content-length"]) == len(r.content)
    assert download(c, s["id"], "xlsx2").status_code == 404
    assert download(c, s["id"], "../etc").status_code == 422


def test_download_requires_login(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c)
    anon = new_client()
    assert anon.get(f"/api/settlements/{s['id']}/download").status_code == 401
    assert anon.get(f"/api/settlements/{s['id']}").status_code == 401


def test_settlement_isolation(user_a, user_b):
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c)
    for method, url, kw in (
        ("GET", f"/api/settlements/{s['id']}", {}),
        ("GET", f"/api/settlements/{s['id']}/download?file=zip", {}),
        ("GET", f"/api/settlements/{s['id']}/download?file=xlsx", {}),
        ("POST", f"/api/settlements/{s['id']}/link", {"json": {"file": "zip"}}),
    ):
        assert_cross_user_404(user_b.client, method, url, **kw)
    assert assert_cross_user_404 and user_b.client.get("/api/settlements").json()["months"] == []
    assert user_b.client.get(f"/api/settle/{MONTH}/versions").json()["versions"] == []
    pb = user_b.client.get(f"/api/settle/{MONTH}/preview").json()
    assert pb["rows"] == [] and pb["latest"] is None and pb["remark_default"] == ""
    # 乙拿甲的存档 id 去生成：冲突，不能覆盖、也看不到甲的存档
    set_header(user_b.client)
    local_entry(user_b.client)
    r = gen(user_b.client, sid=s["id"])
    assert r.status_code == 409 and r.json()["error"] == "id_conflict" and "month" not in r.json()
    assert c.get(f"/api/settlements/{s['id']}").status_code == 200


def test_public_link(user_a, fake_clock):
    c = user_a.client
    set_header(c)
    local_entry(c)
    new_car_trip(c)
    s = generated(c)
    r = c.post(f"/api/settlements/{s['id']}/link", json={"file": "xlsx"})
    assert r.status_code == 201
    link = r.json()
    assert link["url"].startswith(f"{ORIGIN}/d/") and link["name"] == "科希家报销单_2026-11.xlsx"
    token = link["url"].rsplit("/", 1)[1]
    assert len(token) >= 40
    # 库里只存哈希
    with db.tx() as conn:
        stored = conn.execute(sa.select(db.download_links.c.token_hash, db.download_links.c.file)).one()
    assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest() and stored.file == "xlsx"

    anon = TestClient(app, base_url=ORIGIN)  # 不带会话、不带自定义请求头
    r = anon.get(f"/d/{token}")
    assert r.status_code == 200
    assert r.content == download(c, s["id"], "xlsx").content
    assert "filename*=UTF-8''" in r.headers["content-disposition"]
    # 只能下绑定的那个文件：查询参数、别的路径都拿不到别的文件
    assert anon.get(f"/d/{token}", params={"file": "zip"}).content == r.content
    # 多一段路径不是下载链接（落到前端页面或 404），拿不到任何存档文件
    other = anon.get(f"/d/{token}/zip")
    assert other.content != r.content and "attachment" not in other.headers.get("content-disposition", "")
    assert anon.get(f"/d/{token}x").status_code == 404
    bad = anon.get("/d/" + "A" * 43)
    assert bad.status_code == 404 and "链接已过期，请回到小助手重新生成" in bad.text
    assert bad.headers["content-type"].startswith("text/html")
    assert anon.get("/d/short").status_code == 404
    # 24 小时后过期
    fake_clock.advance(hours=24, seconds=1)
    exp = anon.get(f"/d/{token}")
    assert exp.status_code == 404 and "链接已过期" in exp.text
    # 不存在的文件不能建链接；参数不合法 422
    assert c.post(f"/api/settlements/{s['id']}/link", json={"file": "xlsx2"}).status_code == 404
    assert c.post(f"/api/settlements/{s['id']}/link", json={"file": "../x"}).status_code == 422


def test_public_link_dies_with_disabled_account(user_a, admin):
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c)
    token = c.post(f"/api/settlements/{s['id']}/link", json={"file": "zip"}).json()["url"].rsplit("/", 1)[1]
    anon = TestClient(app, base_url=ORIGIN)
    assert anon.get(f"/d/{token}").status_code == 200
    with db.tx() as conn:
        conn.execute(sa.update(db.users).where(db.users.c.id == user_a.id).values(status="disabled"))
    assert anon.get(f"/d/{token}").status_code == 404


def test_link_token_not_in_access_log():
    from app.logredact import redact

    assert redact("/d/abcDEF_123-xyz") == "/d/***"
    assert redact("/d/abc?x=1") == "/d/***?x=1"


# ---------------------------------------------------------------------------
# 复用：month_totals（PR-F 统计页用）和首页、预览对得上


def test_month_totals_matches_summary_and_preview(user_a):
    c = user_a.client
    scenario(c)
    with db.tx() as conn:
        t = settlement.month_totals(conn, user_a.id, 2026, 11)
    summ = c.get("/api/summary", params={"month": MONTH}).json()
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert str(t.total) == summ["total"] == p["totals"]["total"]
    assert str(t.subsidy) == summ["subsidy"] == p["totals"]["subsidy"]
    assert str(t.expense) == summ["expense"]
    assert t.invoice_count == summ["invoice_count"]
    assert str(t.car_amount) == summ["car_amount"] and t.car_km == Decimal(summ["car_km"])
    assert t.car_rate == Decimal("1.5")
    assert t.transport + t.lodging + t.entertain + t.office == t.expense
    assert all(isinstance(v, Decimal) for v in (t.total, t.subsidy, t.car_amount, t.car_km))


def _edit_trip(c, ids):
    body = {"region": "南京江宁", "start_date": "2026-11-10", "end_date": "2026-11-14"}
    r = c.put(f"/api/trips/{ids['trip']}", json=body)
    assert r.status_code == 200, r.text


def _edit_car(c, ids):
    car = c.get(f"/api/car-trips/{ids['car']}").json()
    body = {
        k: car[k] for k in ("start_date", "end_date", "origin", "destination", "round_trip", "work_content", "remark")
    }
    r = c.put(f"/api/car-trips/{ids['car']}", json={**body, "km": "280", "toll_amount": ""})
    assert r.status_code == 200, r.text


def _add_attachment(c, ids):
    uploaded(c, ids["entry"], img("new"), "other")


def _delete_attachment(c, ids):
    assert c.delete(f"/api/attachments/{ids['att']}").status_code == 204


def _add_nav(c, ids):
    assert upload_nav(c, ids["car"], PNG + b"nav2").status_code == 201


@pytest.mark.parametrize(
    "change",
    [
        _edit_trip,
        _edit_car,
        _add_attachment,
        _delete_attachment,
        _add_nav,
        lambda c, ids: set_header(c, name="测试甲改"),
        lambda c, ids: set_header(c, title="经理"),
        lambda c, ids: set_header(c, phone_display="13900000000"),
        lambda c, ids: ids["admin"].put("/api/settings/car-rate", json={"rate": "1.6"}),
        lambda c, ids: local_entry(c, date="2026-11-20"),
        lambda c, ids: new_trip(c, region="常州", start="2026-10-28", end="2026-11-01"),
    ],
    ids=[
        "trip",
        "car_km",
        "add_att",
        "del_att",
        "add_nav",
        "name",
        "title",
        "phone",
        "rate",
        "new_entry",
        "new_cross_trip",
    ],
)
def test_each_input_change_marks_changed(user_a, admin, fake_clock, change):
    """data_hash 覆盖参与计算的每一项：任何一项单独变了，存档都标「有改动」。"""
    c = user_a.client
    set_header(c)
    trip = new_trip(c)
    e = trip_entry(c, trip["id"])
    att = uploaded(c, e["id"])
    car = new_car_trip(c)
    s = generated(c)
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is False
    fake_clock.advance(seconds=1)
    change(c, {"trip": trip["id"], "entry": e["id"], "att": att["id"], "car": car["id"], "admin": admin.client})
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is True


def test_unrelated_changes_do_not_mark_changed(user_a, fake_clock):
    """别的月份的账、本月备注不算「数据」，不让存档变成「有改动」。"""
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c, remark="一")
    local_entry(c, date="2026-10-05")
    new_car_trip(c, start_date="2026-12-01", end_date="2026-12-01")
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is False


# ---------------------------------------------------------------------------
# 待补（没填金额的记账，黄总 12/1 反馈）


def test_pending_entries_excluded_and_need_ack(user_a, user_b):
    c = user_a.client
    set_header(c)
    local_entry(c, client="甲公司", amt_entertain="50")
    pend = local_entry(c, client="待补公司", date="2026-11-06", amt_entertain="")
    assert pend["pending"] is True
    uploaded(c, pend["id"], img("pend"), name="待补发票.jpg")

    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["pending_entries"] == [
        {
            "id": pend["id"],
            "date": "2026-11-06",
            "client": "待补公司",
            "region": None,
            "attachment_count": 1,
            "reason": "no_amount",
        }
    ]
    assert len(p["rows"]) == 1 and p["totals"]["invoice_count"] == 0
    summary = c.get("/api/summary", params={"month": MONTH}).json()
    assert summary["pending_count"] == 1 and summary["invoice_count"] == 0
    # 别人看不到甲的待补
    assert user_b.client.get(f"/api/settle/{MONTH}/preview").json()["pending_entries"] == []

    # 不带确认：409，不出存档
    r = gen(c)
    assert r.status_code == 409 and r.json()["error"] == "pending_entries"
    assert [x["id"] for x in r.json()["pending_entries"]] == [pend["id"]]
    assert c.get(f"/api/settle/{MONTH}/versions").json()["versions"] == []

    # 带确认：生成，报销单里没有这一笔，发票不计数、不打包
    r = c.post(
        f"/api/settle/{MONTH}/generate",
        json={"id": str(uuid.uuid4()), "remark": "", "include_pending_ack": True},
    )
    assert r.status_code == 201, r.text
    s1 = r.json()
    assert s1["totals"]["invoice_count"] == 0
    assert s1["totals"]["files"] == []
    sheet = unzip(download(c, s1["id"], "xlsx").content)["xl/worksheets/sheet1.xml"].decode()
    assert "甲公司" in sheet and "待补公司" not in sheet

    # 补上金额：不再待补，下一版包含它，发票计数
    r = c.put(
        f"/api/entries/{pend['id']}",
        json={
            "mode": "local",
            "client": "待补公司",
            "date": "2026-11-06",
            "amt_office": "8.8",
            "amount_mode": "manual",
        },
    )
    assert r.status_code == 200 and r.json()["pending"] is False
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["pending_entries"] == [] and p["latest"]["changed"] is True
    s2 = generated(c)
    assert s2["totals"]["invoice_count"] == 1 and len(s2["totals"]["files"]) == 1


def test_ofd_invoice_counted_and_packed(user_a):
    c = user_a.client
    set_header(c)
    e1 = local_entry(c, client="甲公司", amt_entertain="50")
    uploaded(c, e1["id"], OFD, name="全电发票.ofd", content_type="application/ofd")
    s = generated(c)
    assert s["totals"]["invoice_count"] == 1
    files = unzip(download(c, s["id"]).content)
    ofds = [n for n in files if n.endswith(".ofd")]
    assert len(ofds) == 1 and files[ofds[0]] == OFD


# ---------------------------------------------------------------------------
# PR-T：摘要按行展开的两个开关、排法都记进 data_hash；附件编号跟着报销单上的行走


@pytest.mark.parametrize(
    ("attr", "value"),
    [("SUMMARY_LAYOUT", "merged"), ("LINES_HEAD_TITLE", True), ("MERGE_SAME_DAY_SUMMARY", True)],
)
def test_layout_switch_marks_changed(user_a, monkeypatch, attr, value):
    """换排法或任何一个开关，同样的数据生成的文件会变：旧存档要显示「有改动」（第 2 轮两路评审）。"""
    c = user_a.client
    set_header(c)
    trip = new_trip(c)
    trip_entry(c, trip["id"], description="打车")
    s = generated(c)
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is False
    monkeypatch.setattr(f"app.rules.settle.{attr}", value)
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is True


@pytest.mark.parametrize("merge", [False, True])
def test_zip_numbering_follows_summary_lines_same_day_a_b_a(user_a, fake_clock, monkeypatch, merge):
    """同一天按录入先后记「打车、吃饭、打车」各带一张票：报销单上的摘要行和报销包里的发票编号一个顺序。
    不并（生产）：打车、吃饭、打车；并（开关）：打车（两笔）、吃饭——附件 1、3 在前，2 在后。"""
    monkeypatch.setattr("app.rules.settle.MERGE_SAME_DAY_SUMMARY", merge)
    c = user_a.client
    set_header(c)
    trip = new_trip(c)
    tags = []
    for i, desc in enumerate(["打车", "吃饭", "打车"]):
        fake_clock.advance(seconds=1)
        e = trip_entry(c, trip["id"], date="2026-11-11", description=desc, amt_transport=f"{10 + i}.00")
        uploaded(c, e["id"], img(f"t{i}"))
        tags.append(img(f"t{i}"))
    s = generated(c)
    files = unzip(download(c, s["id"]).content)
    invoices = sorted(n for n in files if n.startswith("发票/") and not n.endswith("/"))
    order = [tags.index(files[n]) for n in invoices]
    sheet = files[f"科希家报销单_{MONTH}.xlsx"]
    with zipfile.ZipFile(io.BytesIO(sheet)) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    summaries = list(re.findall(r'<c r="C\d+"[^>]*t="inlineStr"><is><t[^>]*>([^<]*)</t>', xml))
    if merge:
        assert order == [0, 2, 1]
        assert "11.11 打车" in summaries and summaries.count("11.11 打车") == 1
    else:
        assert order == [0, 1, 2]
        assert [x for x in summaries if x.startswith("11.11")] == ["11.11 打车", "11.11 吃饭", "11.11 打车"]
