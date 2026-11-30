"""统计（PR-F，11/30 强哥提、黄总同意）：月度和年度统计。

口径和结算一致，不另写一套：
- 每个月的四类、补贴、车补都取自 PR-D 的 `settlement.month_totals`（= PR3 `build_rows` policy=boss、
  `car_km_total` × **当前**标准 → `car_amount`），和结算预览是同一份数字；统计不读存档。
- 当月合计 = 主报销单合计（四类 + 补贴，结算预览的「合计」）+ 车补金额。
- 出差次数：返回日落在该月的行程数（和补贴归属同一口径；当天往返也算一次）。这是结算里没有的、统计唯一新增的数。
- 年度 = 12 个月各自按上面算再相加；全年公里 = 12 个月车补公里之和。

所有查询都按 user_id 过滤；user_id 只来自登录会话。
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal

import sqlalchemy as sa

from . import car, db, ledger, rules, settlement

ZERO = Decimal("0")
CATEGORIES = ("transport", "lodging", "entertain", "office")


@dataclass(frozen=True)
class MonthStats:
    month: str
    totals: settlement.MonthTotals
    trip_count: int

    @property
    def total(self) -> Decimal:
        """当月合计 = 主报销单合计 + 车补金额。"""
        return self.totals.total + self.totals.car_amount


@contextmanager
def snapshot() -> Iterator[sa.Connection]:
    """一年 12 个月在同一个快照里算：读到一半有人记账，年合计和各月加起来也对得上。"""
    with db.engine().connect() as conn:
        conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            yield conn


def trip_counts(conn: sa.Connection, user_id: uuid.UUID, start: dt.date, end: dt.date) -> Counter[str]:
    """[start, end) 里返回日所在月份 → 行程数。"""
    t = db.trips
    ends = conn.execute(
        sa.select(t.c.end_date).where(t.c.user_id == user_id, t.c.end_date >= start, t.c.end_date < end)
    ).scalars()
    return Counter(rules.month_of(d) for d in ends)


def month_stats(conn: sa.Connection, user_id: uuid.UUID, month: str) -> MonthStats:
    y, m = int(month[:4]), int(month[5:7])
    start, end = ledger.month_bounds(month)
    return MonthStats(
        month=month,
        totals=settlement.month_totals(conn, user_id, y, m),
        trip_count=trip_counts(conn, user_id, start, end)[month],
    )


def year_stats(conn: sa.Connection, user_id: uuid.UUID, year: int) -> list[MonthStats]:
    counts = trip_counts(conn, user_id, dt.date(year, 1, 1), dt.date(year + 1, 1, 1))
    out = []
    for m in range(1, 13):
        month = f"{year:04d}-{m:02d}"
        out.append(MonthStats(month, settlement.month_totals(conn, user_id, year, m), counts[month]))
    return out


# ---------------------------------------------------------------------------
# JSON（金额一律字符串）


def _money(v: Decimal) -> str:
    return ledger.money_str(v)


def month_json(s: MonthStats) -> dict:
    t = s.totals
    return {
        "month": s.month,
        "total": _money(s.total),
        "main_total": _money(t.total),
        "transport": _money(t.transport),
        "lodging": _money(t.lodging),
        "entertain": _money(t.entertain),
        "office": _money(t.office),
        "subsidy": _money(t.subsidy),
        "car_amount": _money(t.car_amount),
        "car_km": car.plain(t.car_km),
        "car_rate": car.plain(t.car_rate),
        "trip_count": s.trip_count,
        "car_trip_count": t.car_trip_count,
        "invoice_count": t.invoice_count,
    }


def year_json(year: int, months: list[MonthStats]) -> dict:
    def total_of(f) -> Decimal:
        return sum((f(s) for s in months), ZERO)

    totals = {
        "total": _money(total_of(lambda s: s.total)),
        "main_total": _money(total_of(lambda s: s.totals.total)),
        **{c: _money(total_of(lambda s, c=c: getattr(s.totals, c))) for c in CATEGORIES},
        "subsidy": _money(total_of(lambda s: s.totals.subsidy)),
        "car_amount": _money(total_of(lambda s: s.totals.car_amount)),
        "car_km": car.plain(total_of(lambda s: s.totals.car_km)),
        "trip_count": sum(s.trip_count for s in months),
        "car_trip_count": sum(s.totals.car_trip_count for s in months),
        "invoice_count": sum(s.totals.invoice_count for s in months),
    }
    return {
        "year": year,
        "car_rate": car.plain(months[0].totals.car_rate),
        "months": [month_json(s) for s in months],
        "totals": totals,
    }


def archive_json(conn: sa.Connection, user_id: uuid.UUID, month: str) -> dict | None:
    """这个月有没有存档（月度统计页「查看存档」用）：最新一版的版本号和 id；没有返回 None。"""
    s_t = db.settlements
    row = conn.execute(
        sa.select(s_t.c.id, s_t.c.version)
        .where(s_t.c.user_id == user_id, s_t.c.month == month)
        .order_by(s_t.c.version.desc())
        .limit(1)
    ).first()
    return None if row is None else {"id": str(row.id), "version": row.version}
