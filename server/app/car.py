"""车补的公共函数：车补标准（settings.car_rate_per_km）、公里数解析、车补转 JSON、按月取车补。

plan.md PR9、L6-13、L6-14。

金额一律调 PR3 的 `rules.car_amount`（公里总计 × 标准，对总数四舍五入到分），不另写一套。
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from decimal import Decimal

import sqlalchemy as sa

from . import amap, db, ledger, rules
from .errors import ApiError

RATE_KEY = "car_rate_per_km"
DEFAULT_RATE = Decimal("1.5")
# 标准：> 0，最多两位小数；上限和存档列 numeric(8,2) 留足余量
_RATE_RE = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,2})?$")
# 公里：最多一位小数（numeric(8,1)），一条最多 99999.9
_KM_RE = re.compile(r"^[0-9]{1,5}(\.[0-9])?$")
PLACE_MAX = 50
WORK_MAX = 20  # plan.md L6-2：车补单「工作内容」列窄，限 20 字
REMARK_MAX = 50
TOLL_DESCRIPTION = "过路费（车补）"


def plain(v: Decimal) -> str:
    """去掉多余的 0：279、139.5、1.5（和车补单的写法一致，L6-14）。"""
    s = format(Decimal(v).normalize(), "f")
    return "0" if s in ("-0", "") else s


def parse_rate(raw: str) -> Decimal:
    s = raw.strip()
    if not _RATE_RE.fullmatch(s):
        if re.fullmatch(r"[0-9]+\.[0-9]{3,}", s):
            msg = "车补标准最多两位小数"
        elif s.startswith("-"):
            msg = "车补标准要大于 0"
        else:
            msg = "车补标准要填 0.01 到 999.99 之间的数字"
        raise ApiError(422, "invalid", msg, fields=["rate"])
    v = Decimal(s)
    if v <= 0:
        raise ApiError(422, "invalid", "车补标准要大于 0", fields=["rate"])
    return v


def get_rate(conn: sa.Connection) -> Decimal:
    """当前的车补标准（全局设置，管理员可改）。库里没有这一项时用默认 1.5。"""
    s = db.settings
    raw = conn.execute(sa.select(s.c.value).where(s.c.key == RATE_KEY)).scalar_one_or_none()
    if raw is None:
        return DEFAULT_RATE
    return Decimal(raw)


def parse_km(raw: str, field: str = "km") -> Decimal:
    s = raw.strip()
    if not _KM_RE.fullmatch(s):
        if s == "":
            msg = "请填公里数"
        elif re.fullmatch(r"[0-9]+\.[0-9]{2,}", s):
            msg = "公里数最多一位小数"
        elif s.startswith("-"):
            msg = "公里数要大于 0"
        elif re.fullmatch(r"[0-9]{6,}(\.[0-9]*)?", s):
            msg = "公里数太大了"
        else:
            msg = "公里数要填数字"
        raise ApiError(422, "invalid", msg, fields=[field])
    v = Decimal(s)
    if v <= 0:
        raise ApiError(422, "invalid", "公里数要大于 0", fields=[field])
    return v


def amount_str(km: Decimal, rate: Decimal) -> str:
    return ledger.money_str(rules.car_amount(Decimal(km), rate))


def toll_json(e, counts: tuple[int, int]) -> dict:
    return {
        "entry_id": str(e.id),
        "amount": ledger.money_str(e.amt_transport),
        "mode": e.mode,
        "client": e.client,
        "date": e.date.isoformat(),
        "invoice_count": counts[0],
        "other_count": counts[1],
    }


def car_trip_json(c, rate: Decimal, *, trip=None, toll=None, toll_counts=(0, 0), nav_count: int = 0) -> dict:
    return {
        "id": str(c.id),
        "trip_id": str(c.trip_id) if c.trip_id else None,
        "trip": ledger.trip_brief(trip) if trip is not None else None,
        "start_date": c.start_date.isoformat(),
        "end_date": c.end_date.isoformat(),
        # 归属月 = 结束日所在月（design.md 5.1）
        "month": rules.month_of(c.end_date),
        "origin": c.origin,
        "destination": c.destination,
        "round_trip": c.round_trip,
        "km": plain(c.km),
        "km_source": c.km_source,
        "amap_oneway_km": plain(c.amap_oneway_km) if c.amap_oneway_km is not None else None,
        # 高德单程对应的两种填法（L6-1：往返先乘 2 再四舍五入；单程四舍五入）：改车补页切单程 / 往返时用
        "amap_km": (
            {
                "round_trip": plain(amap.billed_km(c.amap_oneway_km, True)),
                "one_way": plain(amap.billed_km(c.amap_oneway_km, False)),
            }
            if c.amap_oneway_km is not None
            else None
        ),
        "work_content": c.work_content,
        "remark": c.remark,
        "rate": plain(rate),
        "amount": amount_str(c.km, rate),
        "toll": toll_json(toll, toll_counts) if toll is not None else None,
        "nav_count": nav_count,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def nav_counts(conn: sa.Connection, user_id: uuid.UUID, car_ids: Iterable[uuid.UUID]) -> dict:
    ids = list(car_ids)
    if not ids:
        return {}
    a = db.attachments
    rows = conn.execute(
        sa.select(a.c.car_trip_id, sa.func.count())
        .where(a.c.user_id == user_id, a.c.car_trip_id.in_(ids))
        .group_by(a.c.car_trip_id)
    ).all()
    return dict(rows)


def tolls_of(conn: sa.Connection, user_id: uuid.UUID, car_ids: Iterable[uuid.UUID]) -> dict:
    """{车补 id: 过路费记账}"""
    ids = list(car_ids)
    if not ids:
        return {}
    e = db.entries
    rows = conn.execute(
        sa.select(e).where(e.c.user_id == user_id, e.c.car_trip_id.in_(ids)).order_by(e.c.created_at, e.c.id)
    ).all()
    out: dict = {}
    for r in rows:
        out.setdefault(r.car_trip_id, r)
    return out


def jsons(conn: sa.Connection, user_id: uuid.UUID, rows: list, rate: Decimal) -> list[dict]:
    """一批车补转 JSON：行程、过路费记账（和它的发票张数）、导航截图张数一次取齐。"""
    ids = [x.id for x in rows]
    tolls = tolls_of(conn, user_id, ids)
    counts = ledger.attachment_counts(conn, user_id, [x.id for x in tolls.values()])
    navs = nav_counts(conn, user_id, ids)
    trip_ids = {x.trip_id for x in rows if x.trip_id}
    t = db.trips
    trips = (
        {x.id: x for x in conn.execute(sa.select(t).where(t.c.user_id == user_id, t.c.id.in_(trip_ids))).all()}
        if trip_ids
        else {}
    )
    out = []
    for c in rows:
        toll = tolls.get(c.id)
        out.append(
            car_trip_json(
                c,
                rate,
                trip=trips.get(c.trip_id),
                toll=toll,
                toll_counts=counts.get(toll.id, (0, 0)) if toll is not None else (0, 0),
                nav_count=navs.get(c.id, 0),
            )
        )
    return out


def month_car_trips(conn: sa.Connection, user_id: uuid.UUID, month: str) -> list:
    """结算月的车补：按结束日归属。按开始日、建立时间排。"""
    start, end = ledger.month_bounds(month)
    ct = db.car_trips
    return conn.execute(
        sa.select(ct)
        .where(ct.c.user_id == user_id, ct.c.end_date >= start, ct.c.end_date < end)
        .order_by(ct.c.start_date, ct.c.created_at, ct.c.id)
    ).all()


def month_totals(rows: list, rate: Decimal) -> dict:
    """公里总计、金额（对总数四舍五入到分，L6-14）。"""
    km = rules.car_km_total([rules.CarTrip(x.start_date, x.end_date, x.origin, x.destination, x.km) for x in rows])
    return {"km_total": plain(km), "rate": plain(rate), "amount": amount_str(km, rate)}
