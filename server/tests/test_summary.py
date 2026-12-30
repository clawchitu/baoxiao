"""首页概览（plan.md PR7 验收：首页合计和 PR3 的规则函数算出的一致）、联想。"""

import datetime as dt
import uuid
from decimal import Decimal

from app import db, ledger, rules

from .conftest import assert_cross_user_404  # noqa: F401 —— 概览不带资源 id，隔离用列表为空来验
from .ledger_helpers import local_entry, new_car_trip, new_trip, trip_entry, uploaded


def _scenario(c):
    """一个月里该有的情况都来一遍：跨月行程（出发月 / 返回月）、同月无记账但过夜的行程（boss 口径补一行）、
    当天往返、本地同客户同天合并、发票和凭证。"""
    cross = new_trip(c, region="苏州工业园", start="2026-10-30", end="2026-11-02")
    trip_entry(c, cross["id"], date="2026-10-30", amt_transport="300")
    trip_entry(c, cross["id"], date="2026-11-02", amt_transport="128.00", description="返程高铁")
    gy = new_trip(c, region="贵阳", start="2026-11-10", end="2026-11-13")
    e1 = trip_entry(c, gy["id"], date="2026-11-10", amt_transport="680", amt_lodging="360", description="售后")
    trip_entry(c, gy["id"], date="2026-11-11", amt_entertain="420.55", amt_office="0.45")
    new_trip(c, region="常州", start="2026-11-20", end="2026-11-22")  # 一笔没记，过了 2 晚
    new_trip(c, region="无锡", start="2026-11-25", end="2026-11-25")  # 当天往返，一笔没记
    new_trip(c, region="杭州", start="2026-11-29", end="2026-12-01")  # 补贴归 12 月
    l1 = local_entry(c, client="无锡XX公司", date="2026-11-05", amt_entertain="680")
    local_entry(c, client=" 无锡XX公司", date="2026-11-05", amt_lodging="0.10")
    uploaded(c, e1["id"])
    uploaded(c, e1["id"])
    uploaded(c, l1["id"])
    uploaded(c, l1["id"], kind="other")


def _rules_rows(user_id, month):
    """不经过接口，直接从库里取数交给 build_rows（policy 默认 boss）。"""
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
            rules.Attachment(id=str(a.id), kind=a.kind, entry_id=str(a.entry_id))
            for a in conn.execute(db.attachments.select().where(db.attachments.c.user_id == user_id))
        ]
    return rules.build_rows(month, trips, entries, atts)


def test_summary_total_equals_build_rows(user_a):
    c = user_a.client
    _scenario(c)
    for month in ("2026-10", "2026-11", "2026-12"):
        rows = _rules_rows(user_a.id, month)
        s = c.get("/api/summary", params={"month": month}).json()
        assert Decimal(s["total"]) == sum((r.subtotal for r in rows), Decimal(0)), month
        assert Decimal(s["subsidy"]) == sum((r.subsidy for r in rows), Decimal(0)), month
        assert s["invoice_count"] == sum(r.invoice_count for r in rows), month
        assert s["row_count"] == len(rows), month
    nov = c.get("/api/summary", params={"month": "2026-11"}).json()
    # 费用：128 + 680 + 360 + 420.55 + 0.45 + 680 + 0.10；补贴：苏州 3 晚 + 贵阳 3 晚 + 常州 2 晚（同月无记账照样给）
    assert (nov["expense"], nov["subsidy"], nov["total"], nov["invoice_count"]) == ("2269.10", "640.00", "2909.10", 3)
    dec = c.get("/api/summary", params={"month": "2026-12"}).json()
    assert (dec["expense"], dec["subsidy"], dec["total"]) == ("0.00", "160.00", "160.00")
    assert c.get("/api/summary", params={"month": "2026-10"}).json()["subsidy"] == "0.00"


def test_summary_ongoing_trips_and_recent(user_a, fake_clock):
    c = user_a.client
    nj = new_trip(c, region="南京江宁", start="2026-11-27", end="2026-11-30")
    new_trip(c, region="已结束", start="2026-11-01", end="2026-11-29")
    new_trip(c, region="还没去", start="2026-12-01", end="2026-12-02")
    for i in range(6):
        fake_clock.advance(minutes=1)
        trip_entry(c, nj["id"], date="2026-11-28", amt_transport=f"{i + 1}", description=f"第{i}笔")
    s = c.get("/api/summary").json()
    assert s["month"] == "2026-11" and s["today"] == "2026-11-30"
    assert [t["region"] for t in s["ongoing"]] == ["南京江宁"]
    assert s["ongoing"][0]["day_index"] == 4 and s["ongoing"][0]["expense_total"] == "21.00"
    assert s["ongoing"][0]["subsidy"] == "240.00"
    assert [e["description"] for e in s["recent"]] == ["第5笔", "第4笔", "第3笔", "第2笔", "第1笔"]
    assert s["recent"][0]["trip"]["region"] == "南京江宁"
    assert (s["car_km"], s["car_amount"]) == ("0", "0.00")
    # 时区按上海：上海 12-01 00:30 时，南京江宁（到 11-30）已不在进行中
    fake_clock.t = dt.datetime(2026, 11, 30, 16, 30, tzinfo=dt.UTC)
    s = c.get("/api/summary").json()
    assert s["today"] == "2026-12-01" and [t["region"] for t in s["ongoing"]] == ["还没去"]


def test_grand_total_adds_car(user_a, fake_clock):
    """首页大数 = 费用 + 补贴 + 车补（黄总 12/30）；报销单那张的合计不变。车补按结束日归属月。"""
    c = user_a.client
    _scenario(c)
    before = c.get("/api/summary", params={"month": "2026-11"}).json()
    assert before["grand_total"] == before["total"] == "2909.10" and before["recent_cars"] == []
    for _ in range(6):
        fake_clock.advance(minutes=1)
        last = new_car_trip(c, km="10")
    fake_clock.advance(minutes=1)
    new_car_trip(c, km="100", start_date="2026-11-30", end_date="2026-12-01")
    s = c.get("/api/summary", params={"month": "2026-11"}).json()
    assert (s["expense"], s["subsidy"], s["total"]) == ("2269.10", "640.00", "2909.10")
    assert (s["car_km"], s["car_amount"], s["grand_total"]) == ("60", "90.00", "2999.10")
    assert [k["id"] for k in s["recent"]] == [k["id"] for k in before["recent"]]
    assert len(s["recent_cars"]) == 5 and s["recent_cars"][1]["id"] == last["id"]  # 新的在前，最多 5 条
    dec = c.get("/api/summary", params={"month": "2026-12"}).json()
    assert (dec["total"], dec["car_amount"], dec["grand_total"]) == ("160.00", "150.00", "310.00")


def test_grand_total_reads_one_snapshot(user_a, monkeypatch):
    """取完记账、还没取车补时，别处存了一条带过路费的车补：要么都算，要么都不算，不会只算车补漏掉过路费。"""
    c = user_a.client
    real = ledger.month_rows

    def then_add_car(*a):
        rows = real(*a)
        monkeypatch.setattr(ledger, "month_rows", real)
        new_car_trip(c, km="10", toll_amount="35")
        return rows

    monkeypatch.setattr(ledger, "month_rows", then_add_car)
    s = c.get("/api/summary", params={"month": "2026-11"}).json()
    assert (s["grand_total"], s["car_amount"], s["recent"], s["recent_cars"]) == ("0.00", "0.00", [], [])
    s = c.get("/api/summary", params={"month": "2026-11"}).json()
    assert (s["total"], s["car_amount"], s["grand_total"]) == ("35.00", "15.00", "50.00")


def test_summary_is_per_user(user_a, user_b):
    _scenario(user_a.client)
    new_car_trip(user_a.client)
    s = user_b.client.get("/api/summary", params={"month": "2026-11"}).json()
    assert (s["total"], s["invoice_count"], s["ongoing"], s["recent"]) == ("0.00", 0, [], [])
    assert (s["grand_total"], s["car_amount"], s["recent_cars"]) == ("0.00", "0.00", [])


def test_summary_bad_month(user_a):
    assert user_a.client.get("/api/summary", params={"month": "2026-1"}).status_code == 422


def test_suggest_regions_and_clients(user_a, user_b, fake_clock):
    c = user_a.client
    for i in range(12):
        fake_clock.advance(minutes=1)
        new_trip(c, region=f"地点{i:02d}")
    fake_clock.advance(minutes=1)
    new_trip(c, region="地点03")  # 又去了一次，排到最前
    r = c.get("/api/suggest/regions").json()["items"]
    assert len(r) == 10 and r[0] == "地点03" and r[1] == "地点11" and "地点00" not in r
    assert c.get("/api/suggest/regions", params={"q": "点1"}).json()["items"] == ["地点11", "地点10"]
    assert c.get("/api/suggest/regions", params={"q": "%"}).json()["items"] == []

    fake_clock.advance(minutes=1)
    local_entry(c, client="无锡XX公司")
    fake_clock.advance(minutes=1)
    local_entry(c, client="常州YY_厂")
    assert c.get("/api/suggest/clients").json()["items"] == ["常州YY_厂", "无锡XX公司"]
    assert c.get("/api/suggest/clients", params={"q": "_"}).json()["items"] == ["常州YY_厂"]
    # 乙看不到甲用过的
    assert user_b.client.get("/api/suggest/clients").json()["items"] == []
    assert user_b.client.get("/api/suggest/regions").json()["items"] == []


def test_suggest_and_summary_require_login(client):
    for url in (
        "/api/summary",
        "/api/suggest/clients",
        "/api/suggest/regions",
        "/api/rules/subsidy?start_date=2026-11-01",
    ):
        assert client.get(url).status_code == 401, url


def test_month_rows_only_reads_own_data(user_a, user_b):
    """为 build_rows 取数的查询带 user_id：乙的记账、行程不会混进甲的报销单行。"""
    _scenario(user_b.client)
    t = new_trip(user_a.client, region="甲的", start="2026-11-03", end="2026-11-04")
    trip_entry(user_a.client, t["id"], date="2026-11-03", amt_office="1")
    from app.ledger import month_rows

    with db.tx() as conn:
        rows = month_rows(conn, user_a.id, "2026-11")
    assert [(r.region, r.subtotal) for r in rows] == [("甲的", Decimal("81.00"))]
    assert uuid.UUID(rows[0].trip_id) == uuid.UUID(t["id"])


def test_query_params_with_nul_or_out_of_range_month_are_not_500(user_a):
    """查询参数里的 NUL、年份越界的月份：422 或照常返回，不 500（自审必须修 1 的回归测试）。"""
    c = user_a.client
    local_entry(c)
    assert c.get("/api/suggest/clients", params={"q": "a\x00b"}).status_code == 200
    assert c.get("/api/suggest/regions", params={"q": "\x00"}).status_code == 200
    for month in ("0000-01", "9999-12", "1999-12", "2100-01"):
        assert c.get("/api/entries", params={"month": month}).status_code == 422, month
        assert c.get("/api/summary", params={"month": month}).status_code == 422, month
    assert c.get("/api/summary", params={"month": "2099-12"}).status_code == 200
