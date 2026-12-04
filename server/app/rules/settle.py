"""补贴与成行规则（design.md 第 4、8 节；plan.md 0.1、L2、L6-4、D1、Q3）。

与原版 `reference/v13/server/server.py` 的 `nights / subsidy_month / date_range / settle()` 对应，
差异只有两处，都是计划里定好的：
- policy="boss"（生产默认，黄总 11/30 拍板）：同月行程在返回月没有记账、但过夜 > 0 时，也补一行只含补贴的，
  摘要「出差补贴」。policy="original" 是原版行为（同月行程无记账不出行），只给黄金样本比对用。
- 行的顺序按录入先后（黄总 12/4 定，推翻 D1 / L6-4 的「按日期」，对齐他的 11 月样例），排序键只在 row_sort_key。
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from .models import CENT, ZERO, Attachment, Entry, Row, Sheet, Trip

SUBSIDY_PER_NIGHT = Decimal("80")
ROWS_PER_SHEET = 21  # 模板第 4–24 行
CROSS_MONTH_SUMMARY = "跨月行程补贴"
SAME_MONTH_SUMMARY = "出差补贴"

Policy = Literal["boss", "original"]
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def money(v: Decimal) -> Decimal:
    """两位小数，ROUND_HALF_UP。"""
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def month_of(d: dt.date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def nights(start: dt.date, end: dt.date) -> int:
    return max((end - start).days, 0)


def subsidy(trip: Trip) -> Decimal:
    return nights(trip.start_date, trip.end_date) * SUBSIDY_PER_NIGHT


def subsidy_month(trip: Trip) -> str:
    """补贴归属月 = 返回日所在月。"""
    return month_of(trip.end_date)


def short_date(d: dt.date) -> str:
    return f"{d.month}.{d.day}"


def date_range(start: dt.date, end: dt.date) -> str:
    return short_date(start) if end == start else f"{short_date(start)}-{short_date(end)}"


def _check_month(month: str) -> None:
    if not _MONTH_RE.match(month):
        raise ValueError(f"月份格式应为 YYYY-MM：{month!r}")


class _Group:
    __slots__ = ("kind", "region", "date_text", "trip", "descs", "cats", "entries")

    def __init__(self, kind, region, date_text, trip):
        self.kind = kind
        self.region = region
        self.date_text = date_text
        self.trip = trip
        self.descs: list[str] = []
        self.cats = [ZERO, ZERO, ZERO, ZERO]
        self.entries: list[Entry] = []

    def add(self, e: Entry) -> None:
        desc = (e.description or "").strip()
        if desc and desc not in self.descs:
            self.descs.append(desc)
        for i, v in enumerate((e.amt_transport, e.amt_lodging, e.amt_entertain, e.amt_office)):
            self.cats[i] += v
        self.entries.append(e)


def row_sort_key(trip: Trip | None, entries: tuple[Entry, ...]) -> tuple:
    """一行在报销单上的排序键。行的顺序只由这里定，报销包里的附件编号跟着行走。

    按录入先后（黄总 12/4 定，对齐他的 11 月样例，推翻 D1「按日期」）：有记账的行取这一行最早录入的那笔
    （创建时间、id）；只含补贴的行（没有记账）取行程的创建时间、id。`entries` 已按（创建时间、id）排好。
    """
    if entries:
        return (entries[0].created_at, entries[0].id)
    assert trip is not None
    return (trip.created_at, trip.id)


def build_rows(
    month: str,
    trips: Iterable[Trip],
    entries: Iterable[Entry],
    attachments: Iterable[Attachment],
    policy: Policy = "boss",
) -> list[Row]:
    """结算月 `month`（YYYY-MM）的主报销单行，已排好序。本月没有任何行时返回空列表。

    `trips` 要包含本月记账挂的行程，以及返回日在本月的行程（只含补贴的行由它们补出）。
    `entries` 可以多给，只取日期落在本月的。
    """
    _check_month(month)
    if policy not in ("boss", "original"):
        raise ValueError(f"未知的补贴口径：{policy!r}")
    trip_map = {t.id: t for t in trips}
    # 录入先后（黄总 12/4，见 row_sort_key）：行内记账、摘要、附件都按这个顺序
    month_entries = sorted((e for e in entries if month_of(e.date) == month), key=lambda e: (e.created_at, e.id))

    groups: dict[tuple, _Group] = {}
    for e in month_entries:
        if e.mode == "trip":
            t = trip_map.get(e.trip_id)  # type: ignore[arg-type]
            if t is None:
                raise ValueError(f"记账 {e.id} 挂的行程 {e.trip_id} 不在传入的行程里")
            key = ("T", t.id)
            if key not in groups:
                groups[key] = _Group("trip", t.region, date_range(t.start_date, t.end_date), t)
        else:
            client = (e.client or "").strip()
            key = ("L", client, e.date)
            if key not in groups:
                groups[key] = _Group("local", client, short_date(e.date), None)
        groups[key].add(e)

    invoices: dict[str, int] = {}
    for a in attachments:
        if a.kind == "invoice" and a.entry_id is not None:
            invoices[a.entry_id] = invoices.get(a.entry_id, 0) + 1

    keyed: list[tuple[tuple, Row]] = []
    for g in groups.values():
        sub = subsidy(g.trip) if g.trip is not None and subsidy_month(g.trip) == month else ZERO
        ids = tuple(e.id for e in g.entries)
        row = Row(
            kind=g.kind,
            region=g.region,
            date_text=g.date_text,
            summary="、".join(g.descs),
            transport=money(g.cats[0]),
            lodging=money(g.cats[1]),
            entertain=money(g.cats[2]),
            office=money(g.cats[3]),
            subsidy=money(sub),
            entry_ids=ids,
            invoice_count=sum(invoices.get(i, 0) for i in ids),
            trip_id=g.trip.id if g.trip is not None else None,
        )
        keyed.append((row_sort_key(g.trip, tuple(g.entries)), row))

    # 只含补贴的行：本月是返回月、本月没有这个行程的记账
    for t in trip_map.values():
        if subsidy_month(t) != month or ("T", t.id) in groups:
            continue
        if month_of(t.start_date) != month:
            summary = CROSS_MONTH_SUMMARY
        elif policy == "boss" and nights(t.start_date, t.end_date) > 0:
            summary = SAME_MONTH_SUMMARY
        else:
            continue
        row = Row(
            kind="subsidy_only",
            region=t.region,
            date_text=date_range(t.start_date, t.end_date),
            summary=summary,
            transport=ZERO,
            lodging=ZERO,
            entertain=ZERO,
            office=ZERO,
            subsidy=money(subsidy(t)),
            entry_ids=(),
            invoice_count=0,
            trip_id=t.id,
        )
        keyed.append((row_sort_key(t, ()), row))

    keyed.sort(key=lambda kr: kr[0])
    return [r for _, r in keyed]


def split_sheets(month: str, rows: list[Row]) -> list[Sheet]:
    """每张最多 21 行，超出的进第二张、第三张……（plan.md Q3）。没有行时返回空列表。"""
    _check_month(month)
    return [
        Sheet(month=month, index=i // ROWS_PER_SHEET + 1, rows=tuple(rows[i : i + ROWS_PER_SHEET]))
        for i in range(0, len(rows), ROWS_PER_SHEET)
    ]


def build_sheets(
    month: str,
    trips: Iterable[Trip],
    entries: Iterable[Entry],
    attachments: Iterable[Attachment],
    policy: Policy = "boss",
) -> list[Sheet]:
    return split_sheets(month, build_rows(month, trips, entries, attachments, policy))
