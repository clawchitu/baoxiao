"""统计（PR-F）：月度和年度统计和结算预览对得上、补贴归属返回月、出差次数口径、只能看自己的。

口径（docs/plan.md 3.2「PR-F 统计」）：
- 某月四类、补贴、车补 = 结算的 `month_totals`（build_rows policy=boss；车补 = 结束日在该月的公里总计 × 当前标准）；
- 当月合计 = 结算预览的合计 + 车补金额；
- 出差次数 = 返回日落在该月的行程数（当天往返也算一次）；
- 年度 = 12 个月各自算再相加。
"""

from __future__ import annotations

import datetime as dt
import random
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import db, rules, settlement, stats

from .ledger_helpers import local_entry, new_car_trip, new_trip, trip_entry, uploaded

CATS = ("transport", "lodging", "entertain", "office")
MONEY_KEYS = ("total", "main_total", *CATS, "subsidy", "car_amount")


def month_of(c: TestClient, month: str) -> dict:
    r = c.get(f"/api/stats/month/{month}")
    assert r.status_code == 200, r.text
    return r.json()


def year_of(c: TestClient, year: int | str) -> dict:
    r = c.get(f"/api/stats/year/{year}")
    assert r.status_code == 200, r.text
    return r.json()


def months(year: int) -> list[str]:
    return [f"{year:04d}-{m:02d}" for m in range(1, 13)]


def assert_matches_preview(c: TestClient, month: str, s: dict) -> None:
    """统计的这个月 == 结算预览的这个月（同一套函数算的）。"""
    p = c.get(f"/api/settle/{month}/preview").json()["totals"]
    for k in CATS + ("subsidy",):
        assert s[k] == p[k], (month, k, s[k], p[k])
    assert s["main_total"] == p["total"]
    assert s["car_amount"] == p["car_amount"]
    assert s["car_km"] == p["km_total"]
    assert s["car_rate"] == p["car_rate"]
    assert s["invoice_count"] == p["invoice_count"]
    assert s["car_trip_count"] == p["car_trip_count"]
    assert Decimal(s["total"]) == Decimal(p["total"]) + Decimal(p["car_amount"])
    assert Decimal(s["total"]) == sum((Decimal(s[k]) for k in (*CATS, "subsidy", "car_amount")), Decimal(0))


def assert_money_strings(d: dict) -> None:
    for k in MONEY_KEYS:
        assert isinstance(d[k], str) and Decimal(d[k]).as_tuple().exponent == -2, (k, d[k])


# ---------------------------------------------------------------------------
# 随机数据：统计 == 结算预览；补贴恰好一次、在返回月；年 == 12 个月之和


def random_data(c: TestClient, rng: random.Random) -> list[dict]:
    """经接口录一批随机数据（含跨月、跨年、当天往返、无记账的行程，挂行程 / 不挂行程、带过路费的车补，发票）。"""
    trips = []
    for i in range(rng.randint(4, 9)):
        start = dt.date(2025, 12, 1) + dt.timedelta(days=rng.randint(0, 400))
        end = start + dt.timedelta(days=rng.choice([0, 0, 1, 2, 3, 5, 20, 40]))
        trips.append(new_trip(c, region=f"地区{i}", start=start.isoformat(), end=end.isoformat()))
    for _ in range(rng.randint(8, 20)):
        amt = {
            rng.choice(("amt_transport", "amt_lodging", "amt_entertain", "amt_office")): str(
                Decimal(rng.randint(1, 999999)) / 100
            )
        }
        if rng.random() < 0.7:
            t = rng.choice(trips)
            s, e = dt.date.fromisoformat(t["start_date"]), dt.date.fromisoformat(t["end_date"])
            when = s + dt.timedelta(days=rng.randint(-3, (e - s).days + 3))
            ent = trip_entry(c, t["id"], date=when.isoformat(), **amt)
        else:
            when = dt.date(2025, 12, 1) + dt.timedelta(days=rng.randint(0, 400))
            ent = local_entry(c, client=rng.choice(["客户甲", "客户乙"]), date=when.isoformat(), **amt)
        if rng.random() < 0.4:
            uploaded(c, ent["id"], kind=rng.choice(["invoice", "other"]))
    for _ in range(rng.randint(2, 6)):
        start = dt.date(2025, 12, 1) + dt.timedelta(days=rng.randint(0, 400))
        end = start + dt.timedelta(days=rng.choice([0, 0, 1, 3]))
        extra = {"trip_id": rng.choice(trips)["id"]} if rng.random() < 0.5 else {}
        new_car_trip(
            c,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            km=str(Decimal(rng.randint(10, 9999)) / 10),
            round_trip=rng.random() < 0.5,
            toll_amount=rng.choice(["", "", "35", "12.5"]),
            **extra,
        )
    return trips


def trip_subsidy(trips: list[dict], period: str) -> Decimal:
    """返回日落在 period（"2026" 或 "2026-11"）里的行程，每个过夜行程的补贴恰好算一次。"""
    return sum(
        (
            rules.nights(dt.date.fromisoformat(x["start_date"]), dt.date.fromisoformat(x["end_date"]))
            * rules.SUBSIDY_PER_NIGHT
            for x in trips
            if x["end_date"].startswith(period)
        ),
        Decimal(0),
    )


@pytest.mark.parametrize("seed", [20261130, 7, 42])
def test_random_stats_match_settlement_preview(user_a, seed):
    c = user_a.client
    rng = random.Random(seed)
    trips = random_data(c, rng)
    for year in (2025, 2026, 2027):
        y = year_of(c, year)
        assert y["year"] == year
        assert [m["month"] for m in y["months"]] == months(year)
        for m in y["months"]:
            single = month_of(c, m["month"])
            assert {k: v for k, v in single.items() if k != "archive"} == m
            assert_matches_preview(c, m["month"], m)
            assert_money_strings(m)
            # 出差次数：返回日在这个月的行程（当天往返也算一次）
            assert m["trip_count"] == sum(1 for t in trips if t["end_date"][:7] == m["month"])
            # 补贴：这个月 == 返回日在这个月的过夜行程的补贴之和（跨月的算在返回月）
            assert Decimal(m["subsidy"]) == trip_subsidy(trips, m["month"])
        # 年 = 12 个月相加
        t = y["totals"]
        assert_money_strings(t)
        for k in MONEY_KEYS:
            assert Decimal(t[k]) == sum((Decimal(m[k]) for m in y["months"]), Decimal(0)), k
        assert Decimal(t["car_km"]) == sum((Decimal(m["car_km"]) for m in y["months"]), Decimal(0))
        for k in ("trip_count", "car_trip_count", "invoice_count"):
            assert t[k] == sum(m[k] for m in y["months"])
        # 补贴：每个过夜行程恰好一次，在返回的那一年（那个月）
        assert Decimal(t["subsidy"]) == trip_subsidy(trips, str(year))


def test_month_stats_is_settlement_month_totals(user_a):
    """直接比对象：统计用的就是结算的 month_totals，不是另算的。"""
    c = user_a.client
    random_data(c, random.Random(3))
    with db.tx() as conn:
        for m in range(1, 13):
            month = f"2026-{m:02d}"
            s = stats.month_stats(conn, user_a.id, month)
            assert s.totals == settlement.month_totals(conn, user_a.id, 2026, m)
            assert s.total == s.totals.total + s.totals.car_amount
            assert all(isinstance(v, Decimal) for v in (s.total, s.totals.subsidy, s.totals.car_km))


# ---------------------------------------------------------------------------
# 固定场景


def test_cross_month_subsidy_and_trip_count_in_return_month(user_a):
    c = user_a.client
    cross = new_trip(c, region="苏州", start="2026-10-28", end="2026-11-02")  # 5 晚，返回月 11 月
    trip_entry(c, cross["id"], date="2026-10-28", amt_transport="300")  # 10 月的账留在 10 月
    trip_entry(c, cross["id"], date="2026-11-02", amt_lodging="200")
    oct_, nov = month_of(c, "2026-10"), month_of(c, "2026-11")
    assert oct_["subsidy"] == "0.00" and oct_["trip_count"] == 0
    assert oct_["transport"] == "300.00" and oct_["total"] == "300.00"
    assert nov["subsidy"] == "400.00" and nov["trip_count"] == 1
    assert nov["lodging"] == "200.00" and nov["total"] == "600.00"
    y = year_of(c, 2026)
    assert y["totals"]["subsidy"] == "400.00" and y["totals"]["trip_count"] == 1
    assert y["totals"]["total"] == "900.00"


def test_cross_year_trip_counts_in_january(user_a):
    c = user_a.client
    new_trip(c, region="杭州", start="2025-12-30", end="2026-01-02")  # 3 晚，一笔没记
    assert year_of(c, 2025)["totals"]["subsidy"] == "0.00"
    assert year_of(c, 2025)["totals"]["trip_count"] == 0
    jan = month_of(c, "2026-01")
    assert jan["subsidy"] == "240.00" and jan["trip_count"] == 1 and jan["total"] == "240.00"


def test_same_day_trip_counts_once_without_subsidy(user_a):
    c = user_a.client
    t = new_trip(c, region="常州", start="2026-11-05", end="2026-11-05")
    trip_entry(c, t["id"], date="2026-11-05", amt_transport="50")
    trip_entry(c, t["id"], date="2026-11-05", amt_office="10")
    new_trip(c, region="常州", start="2026-11-06", end="2026-11-06")  # 当天往返、一笔没记：也是一次出差
    s = month_of(c, "2026-11")
    assert s["trip_count"] == 2
    assert s["subsidy"] == "0.00"
    assert s["total"] == "60.00"


def test_car_uses_current_rate_and_end_date_month(user_a, admin):
    c = user_a.client
    new_car_trip(c, start_date="2026-10-31", end_date="2026-11-01", km="279", toll_amount="35")
    new_car_trip(c, start_date="2026-11-17", end_date="2026-11-17", km="112.5", round_trip=False, toll_amount="")
    assert month_of(c, "2026-10")["car_km"] == "0"
    s = month_of(c, "2026-11")
    assert s["car_km"] == "391.5" and s["car_rate"] == "1.5" and s["car_amount"] == "587.25"
    assert s["transport"] == "35.00"  # 过路费记账记在结束日，进 11 月的交通费
    assert s["car_trip_count"] == 2
    r = admin.client.put("/api/settings/car-rate", json={"rate": "1.35"})
    assert r.status_code == 200, r.text
    s2 = month_of(c, "2026-11")
    assert s2["car_rate"] == "1.35" and s2["car_amount"] == "528.53"  # 391.5 × 1.35 = 528.525 → 对总数四舍五入
    y = year_of(c, 2026)
    assert y["car_rate"] == "1.35" and y["totals"]["car_km"] == "391.5" and y["totals"]["car_amount"] == "528.53"
    assert_matches_preview(c, "2026-11", s2)


def test_empty_year_all_zero(user_a):
    y = year_of(user_a.client, 2030)
    assert len(y["months"]) == 12
    for m in y["months"]:
        assert m["total"] == "0.00" and m["trip_count"] == 0 and m["car_km"] == "0"
    assert y["totals"]["total"] == "0.00" and y["totals"]["car_km"] == "0"


def test_month_archive_flag(user_a):
    c = user_a.client
    r = c.put("/api/me/header", json={"name": "测试甲", "dept": "测试部", "title": "", "phone_display": ""})
    assert r.status_code == 200, r.text
    local_entry(c, date="2026-11-05")
    assert month_of(c, "2026-11")["archive"] is None
    g = c.post("/api/settle/2026-11/generate", json={"id": str(uuid.uuid4()), "remark": ""})
    assert g.status_code == 201, g.text
    a = month_of(c, "2026-11")["archive"]
    assert a == {"id": g.json()["id"], "version": 1}
    g2 = c.post("/api/settle/2026-11/generate", json={"id": str(uuid.uuid4()), "remark": ""})
    assert month_of(c, "2026-11")["archive"] == {"id": g2.json()["id"], "version": 2}
    assert month_of(c, "2026-10")["archive"] is None


# ---------------------------------------------------------------------------
# 只能看自己的


def test_each_user_sees_only_own_numbers(user_a, user_b):
    a, b = user_a.client, user_b.client
    t = new_trip(a, region="南京", start="2026-11-10", end="2026-11-13")
    trip_entry(a, t["id"], date="2026-11-11", amt_transport="100")
    new_car_trip(a, start_date="2026-11-20", end_date="2026-11-20", km="100", toll_amount="")
    r = a.put("/api/me/header", json={"name": "测试甲", "dept": "测试部", "title": "工程师", "phone_display": "1"})
    assert r.status_code == 200
    assert a.post("/api/settle/2026-11/generate", json={"id": str(uuid.uuid4()), "remark": ""}).status_code == 201
    local_entry(b, date="2026-11-05", amt_office="7")

    sa_ = month_of(a, "2026-11")
    assert sa_["total"] == "490.00" and sa_["trip_count"] == 1 and sa_["archive"] is not None
    # 乙：只有自己那 7 块；带上甲的 user_id 也一样（接口不认这个参数）
    for params in ({}, {"user_id": str(user_a.id)}, {"user": str(user_a.id)}):
        sb = b.get("/api/stats/month/2026-11", params=params).json()
        assert sb["total"] == "7.00" and sb["office"] == "7.00"
        assert sb["trip_count"] == 0 and sb["car_km"] == "0" and sb["subsidy"] == "0.00"
        assert sb["archive"] is None  # 甲的存档乙看不到
        yb = b.get("/api/stats/year/2026", params=params).json()
        assert yb["totals"]["total"] == "7.00" and yb["totals"]["trip_count"] == 0
    # 甲的数没被乙的请求影响
    assert month_of(a, "2026-11") == sa_
    assert year_of(a, 2026)["totals"]["total"] == "490.00"


def test_requires_login(client):
    for url in ("/api/stats/month/2026-11", "/api/stats/year/2026"):
        assert client.get(url).status_code == 401


def test_disabled_account_cannot_read(user_a, admin):
    r = admin.client.post(f"/api/admin/users/{user_a.id}/disable")
    assert r.status_code in (200, 204), r.text
    assert user_a.client.get("/api/stats/year/2026").status_code == 401


@pytest.mark.parametrize(
    "url",
    [
        "/api/stats/month/2026-13",
        "/api/stats/month/1999-12",
        "/api/stats/month/2026-1",
        "/api/stats/month/abc",
        "/api/stats/year/1999",
        "/api/stats/year/2100",
        "/api/stats/year/26",
        "/api/stats/year/２０２６",
    ],
)
def test_bad_month_or_year_422(user_a, url):
    r = user_a.client.get(url)
    assert r.status_code == 422, r.text


def test_snapshot_is_read_only_consistent(user_a):
    """年度在一个快照里算：返回的 12 个月加起来就是年合计（不会读到一半的数据）。"""
    c = user_a.client
    local_entry(c, date="2026-03-05", amt_office="1.01")
    local_entry(c, date="2026-07-05", amt_office="2.02")
    y = year_of(c, 2026)
    assert y["totals"]["office"] == "3.03"
    assert [m["office"] for m in y["months"] if m["office"] != "0.00"] == ["1.01", "2.02"]


@pytest.mark.parametrize("seed", [20261130, 7, 42, 99])
def test_random_stats_match_generated_archives(user_a, seed):
    """统计 == 结算导出（PR #9 Opus 建议 3，负责人要求「和结算导出一致」）：每个能生成的月真生成一版存档，
    统计的四类、补贴、车补、公里、主报销单合计和「合计 + 车补」都等于存档 settlements.totals 里的数。"""
    c = user_a.client
    r = c.put(
        "/api/me/header", json={"name": "测试甲", "dept": "测试部", "title": "工程师", "phone_display": "13800000001"}
    )
    assert r.status_code == 200, r.text
    random_data(c, random.Random(seed))
    generated = 0
    for year in (2025, 2026, 2027):
        for month in months(year):
            if not c.get(f"/api/settle/{month}/preview").json()["can_generate"]:
                continue
            g = c.post(f"/api/settle/{month}/generate", json={"id": str(uuid.uuid4()), "remark": ""})
            assert g.status_code == 201, g.text
            with db.tx() as conn:
                archived = conn.execute(
                    sa.select(db.settlements.c.totals).where(
                        db.settlements.c.user_id == user_a.id, db.settlements.c.id == uuid.UUID(g.json()["id"])
                    )
                ).scalar_one()
            s = month_of(c, month)
            for k in (*CATS, "subsidy", "car_amount"):
                assert Decimal(s[k]) == Decimal(archived[k]), (month, k, s[k], archived[k])
            assert Decimal(s["main_total"]) == Decimal(archived["total"]), month
            assert Decimal(s["car_km"]) == Decimal(archived["km_total"]), month
            assert Decimal(s["total"]) == Decimal(archived["total"]) + Decimal(archived["car_amount"]), month
            assert s["archive"] is not None, month
            generated += 1
    assert generated >= 3  # 随机数据至少覆盖几个月，不是空比
