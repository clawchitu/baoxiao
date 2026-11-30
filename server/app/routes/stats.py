"""统计接口（PR-F）：只看自己的，接口不接受 user_id（传了也不认），一律按登录的人算。

- `GET /api/stats/month/{YYYY-MM}`：当月合计、四类、补贴、车补（公里、当前标准、金额）、出差次数、有没有存档。
- `GET /api/stats/year/{YYYY}`：12 个月各自的数（柱状图）、全年合计和各类合计、全年车补公里。

口径见 `app/stats.py`：每月的数直接取结算的 `month_totals`，年 = 12 个月相加。
"""

from __future__ import annotations

import re

from fastapi import APIRouter

from .. import clock, ledger, settlement, stats
from ..auth.sessions import Me
from ..errors import ApiError

router = APIRouter(prefix="/api/stats")
YEAR_RE = re.compile(r"^20[0-9]{2}$")  # 和月份、日期范围一致：2000–2099


@router.get("/month/{month}")
def month(month: str, user: Me) -> dict:
    m = ledger.parse_month(month, clock.today())
    with settlement.snapshot_tx() as conn:
        s = stats.month_stats(conn, user.id, m)
        archive = stats.archive_json(conn, user.id, m)
    return {**stats.month_json(s), "archive": archive}


@router.get("/year/{year}")
def year(year: str, user: Me) -> dict:
    if not YEAR_RE.fullmatch(year):
        raise ApiError(422, "invalid", "年份不对（2000–2099）", fields=["year"])
    y = int(year)
    with settlement.snapshot_tx() as conn:
        months = stats.year_stats(conn, user.id, y)
    return stats.year_json(y, months)
