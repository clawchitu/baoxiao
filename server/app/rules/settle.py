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

from .models import CENT, ZERO, Attachment, Detail, Entry, Layout, Line, Row, Sheet, Trip

SUBSIDY_PER_NIGHT = Decimal("80")
ROWS_PER_SHEET = 21  # 模板第 4–24 行
CROSS_MONTH_SUMMARY = "跨月行程补贴"
SAME_MONTH_SUMMARY = "出差补贴"

Policy = Literal["boss", "original"]
# 生产用的摘要排法（PR-T，黄总 12/11）：行程名一行 + 每条摘要一行。金额黄总定了方案 B「每一行各写各的」
# （lines）；方案 A（merged）留着备用，改这一处就能切换。
SUMMARY_LAYOUT: Layout = "lines"
TRIP_TITLE_PREFIX = "出差"
# 方案 B 第一行（没写摘要的几笔 + 补助）的摘要格写不写行程名：黄总 12/11「第一行摘要不填行不行」→ 默认留空
LINES_HEAD_TITLE = False
# 同一天、同一条摘要的几笔并成一行（金额相加）还是各占一行：黄总 12/11 定「写摘要是想简述这一笔的支出」
# → 每笔写了摘要的单独一行，不并
MERGE_SAME_DAY_SUMMARY = False


def layout_key() -> str:
    """排法和两个开关合起来，记进存档的 data_hash：任何一个改了，旧存档都显示「有改动」。"""
    return f"{current_layout()}|head_title={int(LINES_HEAD_TITLE)}|merge_same_day={int(MERGE_SAME_DAY_SUMMARY)}"


def current_layout() -> Layout:
    """现在用的摘要排法。调用时才读 SUMMARY_LAYOUT（测试可以换着试两种方案）。"""
    return SUMMARY_LAYOUT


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


def trip_title(region: str) -> str:
    """行程名：「出差」+ 地点（地点本身已经以「出差」开头就不再加）。"""
    region = region.strip()
    return region if region.startswith(TRIP_TITLE_PREFIX) else TRIP_TITLE_PREFIX + region


class _Group:
    __slots__ = ("kind", "region", "date_text", "trip", "descs", "cats", "entries", "details")

    def __init__(self, kind, region, date_text, trip):
        self.kind = kind
        self.region = region
        self.date_text = date_text
        self.trip = trip
        self.descs: list[str] = []
        self.cats = [ZERO, ZERO, ZERO, ZERO]
        self.entries: list[Entry] = []
        # 写了摘要的记账（PR-T），按录入先后：[日期, 摘要, 记账 id 们, 四类金额]
        self.details: list[list] = []

    def add(self, e: Entry) -> None:
        desc = (e.description or "").strip()
        if desc and desc not in self.descs:
            self.descs.append(desc)
        amts = (e.amt_transport, e.amt_lodging, e.amt_entertain, e.amt_office)
        for i, v in enumerate(amts):
            self.cats[i] += v
        if desc:
            hit = None
            if MERGE_SAME_DAY_SUMMARY:
                hit = next((d for d in self.details if d[0] == e.date and d[1] == desc), None)
            if hit is None:
                hit = [e.date, desc, [], [ZERO, ZERO, ZERO, ZERO]]
                self.details.append(hit)
            hit[2].append(e.id)
            for i, v in enumerate(amts):
                hit[3][i] += v
        self.entries.append(e)

    def detail_rows(self) -> tuple[Detail, ...]:
        """按日期排；同一天按录入先后（add 是按录入先后调的，sorted 是稳定排序）。"""
        items = sorted(self.details, key=lambda d: d[0])
        return tuple(Detail(tuple(ids), d, desc, *(money(v) for v in amts)) for d, desc, ids, amts in items)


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
            title=trip_title(g.region) if g.kind == "trip" else "",
            details=g.detail_rows() if g.kind == "trip" else (),
            trip_summary=g.trip.summary if g.trip is not None else "",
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
            trip_summary=t.summary,
        )
        keyed.append((row_sort_key(t, ()), row))

    keyed.sort(key=lambda kr: kr[0])
    return [r for _, r in keyed]


def detail_text(d: Detail) -> str:
    """「12.8 打车」"""
    return f"{short_date(d.date)} {d.summary}"


def _fold(details: tuple[Detail, ...], keep: int) -> list[tuple[str, str, tuple[Decimal, ...]]]:
    """(日期, 摘要, 四类金额)。摘要条数太多、一个行程一张表放不下时：前 keep-1 条照排，剩下的并进最后一条
    （摘要「；」隔开、金额相加，日期写这几条的起止）。"""
    out = [(short_date(d.date), detail_text(d), (d.transport, d.lodging, d.entertain, d.office)) for d in details]
    if len(out) <= keep:
        return out
    head, rest = details[: keep - 1], details[keep - 1 :]
    text = "；".join(detail_text(d) for d in rest)
    amts = tuple(money(sum((x[2][i] for x in out[keep - 1 :]), ZERO)) for i in range(4))
    return [*out[: len(head)], (date_range(rest[0].date, rest[-1].date), text, amts)]


def row_lines(row: Row, layout: Layout) -> list[Line]:
    """一行（一个行程、一组本地记账或只含补贴）在报销单上实际占的几行。

    只有出差行（kind="trip"）在 merged / lines 下展开：第一行写行程名，下面每条摘要一行。
    本地记账和只含补贴的行不变，一行。一个行程最多占一张表（21 行），多出来的摘要并进最后一行。
    - merged（A）：地区、日期、金额几列纵向合并，只在第一行写；
    - lines（B，黄总 12/11 定的）：只有地区纵向合并；日期第一行写行程起止、下面每行写自己那天；
      金额每行各写各的，第一行 = 没写摘要的那几笔 + 出差补助，摘要格写行程上填的摘要，没填留空（PR-U；
      LINES_HEAD_TITLE 打开时没填写行程名）。
    只含补贴的行：行程上填了摘要就用它，没填还是「出差补贴」「跨月行程补贴」（legacy 不变）。
    """
    if layout != "legacy" and row.kind == "subsidy_only" and row.trip_summary:
        return [Line(row.trip_summary, row.amounts, row.date_text)]
    if layout == "legacy" or row.kind != "trip":
        return [Line(row.summary, row.amounts, row.date_text)]
    if layout not in ("merged", "lines"):
        raise ValueError(f"未知的摘要排法：{layout!r}")
    details = _fold(row.details, ROWS_PER_SHEET - 1)
    if layout == "merged":
        return [Line(row.title, row.amounts, row.date_text), *(Line(t, None, None) for _, t, _ in details)]
    head = tuple(money(row.amounts[i] - sum((a[i] for _, _, a in details), ZERO)) for i in range(4))
    head_text = row.trip_summary or (row.title if LINES_HEAD_TITLE else "")
    first = Line(head_text, (*head, row.subsidy), row.date_text)  # type: ignore[arg-type]
    return [first, *(Line(t, (*a, ZERO), d) for d, t, a in details)]  # type: ignore[arg-type]


def line_entry_order(row: Row, layout: Layout) -> tuple[str, ...]:
    """这一行里的记账，按报销单上的先后（报销包的附件编号跟着它走，PR-N「附件跟着报销单的行走」）。
    展开的出差行：先是行程名那行（没写摘要的那几笔，按录入先后），再按摘要行的顺序；其他情况就是 entry_ids。"""
    if layout == "legacy" or row.kind != "trip":
        return row.entry_ids
    detailed = [i for d in row.details for i in d.entry_ids]
    seen = set(detailed)
    return (*(i for i in row.entry_ids if i not in seen), *detailed)


def line_count(rows: Iterable[Row], layout: Layout) -> int:
    return sum(len(row_lines(r, layout)) for r in rows)


def split_sheets(month: str, rows: list[Row], layout: Layout | None = None) -> list[Sheet]:
    """每张最多 21 行（按实际占的行数算），超出的进第二张、第三张……（plan.md Q3）。一个行程的几行不拆到两张表上。
    没有行时返回空列表。"""
    _check_month(month)
    layout = layout or current_layout()
    groups: list[list[Row]] = []
    used = ROWS_PER_SHEET
    for r in rows:
        n = len(row_lines(r, layout))
        if used + n > ROWS_PER_SHEET:
            groups.append([])
            used = 0
        groups[-1].append(r)
        used += n
    return [Sheet(month=month, index=i + 1, rows=tuple(g), layout=layout) for i, g in enumerate(groups)]


def build_sheets(
    month: str,
    trips: Iterable[Trip],
    entries: Iterable[Entry],
    attachments: Iterable[Attachment],
    policy: Policy = "boss",
    layout: Layout | None = None,
) -> list[Sheet]:
    return split_sheets(month, build_rows(month, trips, entries, attachments, policy), layout)
