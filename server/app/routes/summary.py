"""首页概览、补贴试算、车补金额试算。

合计、费用、补贴、发票张数一律由 PR3 的 `build_rows` 算（policy 用生产默认 boss），不另写一套：
total == 该月主报销单所有行的小计之和（tests/test_summary.py 断言）。
首页大数是 grand_total = total + 车补金额（黄总 12/30，plan.md D26）：只是首页怎么显示，两张单各自的算法和导出不变。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter

from .. import car, clock, db, ledger, settlement
from ..auth.sessions import Me
from ..errors import ApiError

router = APIRouter(prefix="/api")
RECENT = 5


@router.get("/summary")
def summary(user: Me, month: str | None = None) -> dict:
    today = clock.today()
    month_v = ledger.parse_month(month, today)
    e, t = db.entries, db.trips
    # 一个快照里取数：记账和车补是分开查的，中间别处存了一条带过路费的车补，大数会只算进一半（PR #33 Codex 第 1 轮）
    with settlement.snapshot_tx() as conn:
        rows = ledger.month_rows(conn, user.id, month_v)
        pending = ledger.month_pending(conn, user.id, month_v)
        rate = car.get_rate(conn)
        car_totals = car.month_totals(car.month_car_trips(conn, user.id, month_v), rate)
        ongoing = conn.execute(
            sa.select(t)
            .where(t.c.user_id == user.id, t.c.start_date <= today, t.c.end_date >= today)
            .order_by(t.c.start_date.desc(), t.c.created_at.desc())
        ).all()
        spent = {}
        if ongoing:
            spent = dict(
                conn.execute(
                    sa.select(
                        e.c.trip_id,
                        sa.func.sum(e.c.amt_transport + e.c.amt_lodging + e.c.amt_entertain + e.c.amt_office),
                    )
                    # 和行程页、结算同一口径：待补的不算进「已记」
                    .where(e.c.user_id == user.id, e.c.trip_id.in_([x.id for x in ongoing]), ledger.not_pending())
                    .group_by(e.c.trip_id)
                ).all()
            )
        recent = conn.execute(
            sa.select(e).where(e.c.user_id == user.id).order_by(e.c.created_at.desc(), e.c.id.desc()).limit(RECENT)
        ).all()
        ct = db.car_trips
        recent_cars = conn.execute(
            sa.select(ct).where(ct.c.user_id == user.id).order_by(ct.c.created_at.desc(), ct.c.id.desc()).limit(RECENT)
        ).all()
        recent_car_items = car.jsons(conn, user.id, recent_cars, rate)
        counts = ledger.attachment_counts(conn, user.id, [x.id for x in recent])
        trip_ids = {x.trip_id for x in recent if x.trip_id}
        trips = (
            {x.id: x for x in conn.execute(sa.select(t).where(t.c.user_id == user.id, t.c.id.in_(trip_ids))).all()}
            if trip_ids
            else {}
        )
    zero = Decimal("0")
    expense = sum((r.transport + r.lodging + r.entertain + r.office for r in rows), zero)
    subsidy = sum((r.subsidy for r in rows), zero)
    total = sum((r.subtotal for r in rows), zero)
    return {
        "month": month_v,
        "today": today.isoformat(),
        # 首页大数：报销单 + 车补单
        "grand_total": ledger.money_str(total + Decimal(car_totals["amount"])),
        # 报销单那张的合计（不含车补）
        "total": ledger.money_str(total),
        "expense": ledger.money_str(expense),
        "subsidy": ledger.money_str(subsidy),
        "invoice_count": sum(r.invoice_count for r in rows),
        "row_count": len(rows),
        "pending_count": len(pending),
        # 待补的原因（去重，按先后）：首页提示照实说「附件没传完」还是「没填金额」
        "pending_reasons": list(dict.fromkeys(x["reason"] for x in pending)),
        # 车补单独一张，不进报销单的合计（design.md 5.1）：按结束日归属本月的公里总计 × 当前标准
        "car_km": car_totals["km_total"],
        "car_amount": car_totals["amount"],
        "car_rate": car_totals["rate"],
        "ongoing": [
            {
                **ledger.trip_json(x),
                "day_index": (today - x.start_date).days + 1,
                "expense_total": ledger.money_str(spent.get(x.id) or zero),
            }
            for x in ongoing
        ],
        "recent": [ledger.entry_json(x, counts.get(x.id, (0, 0)), trips.get(x.trip_id)) for x in recent],
        # 最近的车补，单独一个字段：页面按建立时间和 recent 并成一列
        "recent_cars": recent_car_items,
    }


@router.get("/rules/subsidy")
def subsidy_preview(user: Me, start_date: dt.date, end_date: dt.date | None = None) -> dict:
    """新建 / 改行程时的补贴卡：过夜、补贴、归属月由服务端按规则算，前端不自己算钱。"""
    ledger.check_date("start_date", "出发日期", start_date)
    end = ledger.check_date("end_date", "返回日期", end_date) if end_date is not None else start_date
    if end < start_date:
        raise ApiError(422, "invalid", "返回日期不能早于出发日期", fields=["end_date"])
    return ledger.subsidy_info(start_date, end)


@router.get("/rules/car-amount")
def car_amount_preview(user: Me, km: str = "") -> dict:
    """记车补时的「公里 × 标准 = 金额」：标准取当前设置，金额由服务端按 PR3 的规则算（对总数四舍五入到分）。

    km 留空只返回当前标准。"""
    with db.tx() as conn:
        rate = car.get_rate(conn)
    if km.strip() == "":
        return {"km": None, "rate": car.plain(rate), "amount": None}
    v = car.parse_km(km)
    return {"km": car.plain(v), "rate": car.plain(rate), "amount": car.amount_str(v, rate)}
