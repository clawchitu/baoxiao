"""车补金额（design.md 5.1；plan.md L6-13、L6-14）。纯函数，不碰数据库。"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from .models import ZERO, CarTrip
from .settle import money


def car_km_total(trips: Iterable[CarTrip]) -> Decimal:
    return sum((t.km for t in trips), ZERO)


def car_amount(km_total: Decimal, rate: Decimal) -> Decimal:
    """金额 = 公里总计 × 标准，对总数四舍五入到分（L6-14），不是逐行舍入再相加。"""
    if not isinstance(km_total, Decimal) or not isinstance(rate, Decimal):
        raise TypeError("公里总计和车补标准必须是 Decimal")
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"车补标准必须是不小于 0 的有限数：{rate}")
    return money(km_total * rate)
