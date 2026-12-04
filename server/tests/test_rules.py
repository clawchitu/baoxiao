"""规则核心：补贴、成行、排序、张数、拆表（design.md 第 4、8 节；plan.md 0.1、L6-4、Q3）。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from app.rules import (
    Attachment,
    Entry,
    Trip,
    build_rows,
    build_sheets,
    date_range,
    nights,
    row_sort_key,
    split_sheets,
    subsidy,
    subsidy_month,
)

T0 = dt.datetime(2026, 11, 1, 9, 0)


def day(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def trip(tid, start, end=None, region="苏州", at=0):
    return Trip(tid, region, day(start), day(end or start), T0 + dt.timedelta(minutes=at))


def te(eid, tid, date, at=0, desc="", **amts):
    return Entry(eid, "trip", day(date), T0 + dt.timedelta(minutes=at), trip_id=tid, description=desc,
                 **{f"amt_{k}": D(v) for k, v in amts.items()})  # fmt: skip


def le(eid, client, date, at=0, desc="", **amts):
    return Entry(eid, "local", day(date), T0 + dt.timedelta(minutes=at), client=client, description=desc,
                 **{f"amt_{k}": D(v) for k, v in amts.items()})  # fmt: skip


def test_nights_subsidy_month():
    assert nights(day("2026-11-01"), day("2026-11-03")) == 2
    assert nights(day("2026-11-05"), day("2026-11-05")) == 0
    t = trip("t", "2026-10-30", "2026-12-02")
    assert subsidy(t) == D(33 * 80) and subsidy_month(t) == "2026-12"
    assert subsidy(trip("t", "2026-11-05")) == 0


def test_date_range():
    assert date_range(day("2026-11-05"), day("2026-11-05")) == "11.5"
    assert date_range(day("2026-10-30"), day("2026-11-02")) == "10.30-11.2"


def test_trip_end_before_start_rejected():
    with pytest.raises(ValueError, match="返回日期不能早于出发日期"):
        trip("t", "2026-11-05", "2026-11-04")


def test_trip_region_trimmed_like_original():
    """原版 add_trip 对地点 strip；规则层同样去首尾空格，空的拒绝。"""
    t = trip("t1", "2026-11-03", "2026-11-04", region=" 杭州 ")
    assert t.region == "杭州"
    [row] = build_rows("2026-11", [t], [te("e1", "t1", "2026-11-03", transport="1")], [])
    assert row.region == "杭州"
    with pytest.raises(ValueError, match="请填出差地点"):
        trip("t2", "2026-11-03", region="  ")


def test_float_amount_rejected():
    with pytest.raises(TypeError):
        Entry("e", "local", day("2026-11-01"), T0, client="甲", amt_transport=1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Entry("e", "local", day("2026-11-01"), T0, client="甲", amt_transport=D("-1"))
    with pytest.raises(ValueError):
        Entry("e", "local", day("2026-11-01"), T0, client="  ", amt_transport=D("1"))
    with pytest.raises(ValueError, match="最多两位小数"):
        Entry("e", "local", day("2026-11-01"), T0, client="甲", amt_transport=D("0.005"))
    with pytest.raises(ValueError, match="至少填一项"):
        Entry("e", "local", day("2026-11-01"), T0, client="甲", amt_transport=D("0.00"))
    Entry("e", "local", day("2026-11-01"), T0, client="甲", amt_transport=D("12.50"))  # 两位小数可以


def test_trip_row_groups_whole_trip_and_sums():
    t = trip("t1", "2026-11-03", "2026-11-06")
    es = [
        te("e1", "t1", "2026-11-03", desc="高铁", transport="153.5"),
        te("e2", "t1", "2026-11-04", desc="住宿", lodging="450", entertain="0.1"),
        te("e3", "t1", "2026-11-05", desc="高铁", transport="0.2", office="35.8"),
    ]
    [row] = build_rows("2026-11", [t], es, [])
    assert row.region == "苏州" and row.date_text == "11.3-11.6"
    assert row.summary == "高铁、住宿"
    assert (row.transport, row.lodging, row.entertain, row.office) == (D("153.70"), D("450"), D("0.1"), D("35.8"))
    assert row.subsidy == D("240") and row.subtotal == D("879.60")


def test_local_rows_by_trimmed_client_and_date():
    es = [
        le("e1", "甲公司", "2026-11-12", transport="10"),
        le("e2", "  甲公司 ", "2026-11-12", entertain="20"),
        le("e3", "甲公司", "2026-11-13", transport="30"),
        le("e4", "乙公司", "2026-11-12", transport="40"),
    ]
    rows = build_rows("2026-11", [], es, [])
    # 行按录入先后（同时录入按 id）：e1 甲 11.12、e3 甲 11.13、e4 乙 11.12（黄总 12/4，推翻 D1）
    assert [(r.region, r.date_text, r.subtotal, r.subsidy) for r in rows] == [
        ("甲公司", "11.12", D("30"), 0),
        ("甲公司", "11.13", D("30"), 0),
        ("乙公司", "11.12", D("40"), 0),
    ]


def test_cross_month_subsidy_in_return_month_only():
    t = trip("t1", "2026-10-30", "2026-11-02")
    es = [te("e1", "t1", "2026-10-28", transport="210"), te("e2", "t1", "2026-11-02", transport="96.5")]
    [oct_] = build_rows("2026-10", [t], es, [])
    [nov] = build_rows("2026-11", [t], es, [])
    assert oct_.subsidy == 0 and oct_.date_text == "10.30-11.2"
    assert nov.subsidy == D("240") and nov.subtotal == D("336.5")


@pytest.mark.parametrize("policy", ["boss", "original"])
def test_cross_month_without_entries_adds_subsidy_row(policy):
    t = trip("t1", "2026-10-29", "2026-11-03", region="南京")
    es = [te("e1", "t1", "2026-10-29", transport="120")]
    [row] = build_rows("2026-11", [t], es, [], policy=policy)
    assert row.kind == "subsidy_only" and row.summary == "跨月行程补贴"
    assert (row.transport, row.lodging, row.entertain, row.office) == (0, 0, 0, 0)
    assert row.subsidy == D("400") and row.subtotal == D("400") and row.entry_ids == ()


def test_boss_same_month_trip_without_entries_gets_subsidy_row():
    """黄总 11/30 拍板（plan.md 0.1）：同月行程当月一笔没记、过了夜，照样补一行「出差补贴」。"""
    t = trip("t1", "2026-11-10", "2026-11-13", region="上海")
    [row] = build_rows("2026-11", [t], [], [])  # 默认 policy="boss"
    assert row.kind == "subsidy_only" and row.summary == "出差补贴"
    assert row.region == "上海" and row.date_text == "11.10-11.13"
    assert row.subsidy == D("240") and row.subtotal == D("240")
    # 原版不出行
    assert build_rows("2026-11", [t], [], [], policy="original") == []


def test_boss_same_month_prebought_ticket():
    """L2 的例子：机票 10.28 提前买记在 10 月，行程 11.10–11.13，11 月没有记账 → 11 月补「出差补贴」240。"""
    t = trip("t1", "2026-11-10", "2026-11-13")
    es = [te("e1", "t1", "2026-10-28", transport="680")]
    [oct_] = build_rows("2026-10", [t], es, [])
    assert oct_.subsidy == 0 and oct_.transport == D("680")
    [nov] = build_rows("2026-11", [t], es, [])
    assert nov.summary == "出差补贴" and nov.subsidy == D("240")
    assert build_rows("2026-11", [t], es, [], policy="original") == []


def test_boss_same_day_trip_without_entries_no_row():
    assert build_rows("2026-11", [trip("t1", "2026-11-10")], [], []) == []


def test_unknown_policy_and_month():
    with pytest.raises(ValueError):
        build_rows("2026-11", [], [], [], policy="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        build_rows("2026-13", [], [], [])
    with pytest.raises(ValueError):
        build_rows("2026-1", [], [], [])


def test_entry_with_missing_trip_raises():
    with pytest.raises(ValueError, match="不在传入的行程里"):
        build_rows("2026-11", [], [te("e1", "nope", "2026-11-01", transport="1")], [])


def test_entries_outside_month_ignored():
    rows = build_rows("2026-11", [], [le("e1", "甲", "2026-10-31", transport="1")], [])
    assert rows == []


def test_sort_by_entry_order():
    """行按录入先后（黄总 12/4，推翻 D1 / L6-4 的按日期）：有记账的行看这一行最早录入的那笔；只含补贴的行看行程的
    创建时间；行内记账也按录入先后（附件编号跟着走）。"""
    t_a = trip("ta", "2026-11-05", "2026-11-08", region="甲地", at=0)
    t_b = trip("tb", "2026-10-20", "2026-11-03", region="乙地", at=1)  # 跨月，本月无记账 → 看行程创建 at=1
    t_c = trip("tc", "2026-11-01", "2026-11-05", region="丙地", at=2)  # 同月无记账（boss）→ 看行程创建 at=2
    es = [
        le("e1", "客户甲", "2026-11-02", at=50, transport="1"),
        te("e2", "ta", "2026-11-09", at=10, transport="1"),  # 行程 ta 最早录入的一笔（日期反而靠后）
        te("e3", "ta", "2026-11-05", at=60, transport="1"),
        le("e4", "客户乙", "2026-11-05", at=40, transport="1"),
        le("e5", "客户丙", "2026-11-05", at=70, transport="1"),
    ]
    rows = build_rows("2026-11", [t_a, t_b, t_c], es, [])
    assert [r.region for r in rows] == ["乙地", "丙地", "甲地", "客户乙", "客户甲", "客户丙"]
    assert rows[2].entry_ids == ("e2", "e3")
    # 排序键只在 row_sort_key 一处
    assert row_sort_key(t_a, (es[1], es[2])) == (es[1].created_at, "e2")
    assert row_sort_key(t_b, ()) == (t_b.created_at, "tb")


def test_invoice_count_only_invoices_on_rows():
    es = [le("e1", "甲", "2026-11-01", transport="1"), le("e2", "乙", "2026-11-01", transport="1")]
    atts = [
        Attachment("a1", "invoice", entry_id="e1"),
        Attachment("a2", "invoice", entry_id="e1"),
        Attachment("a3", "other", entry_id="e1"),
        Attachment("a4", "nav", car_trip_id="c1"),
        Attachment("a5", "invoice", entry_id="e-elsewhere"),
        Attachment("a6", "invoice", entry_id="e2"),
    ]
    rows = build_rows("2026-11", [], es, atts)
    assert [r.invoice_count for r in rows] == [2, 1]
    [sheet] = split_sheets("2026-11", rows)
    assert sheet.invoice_count == 3


def _local_rows(n):
    es, atts = [], []
    for i in range(n):
        es.append(le(f"e{i}", f"客户{i:02d}", "2026-11-01", at=i, transport="1"))
        atts += [Attachment(f"a{i}", "invoice", entry_id=f"e{i}")] * (1 + i % 2)
    return es, atts


@pytest.mark.parametrize(("n", "sizes"), [(0, []), (1, [1]), (21, [21]), (22, [21, 1]), (43, [21, 21, 1])])
def test_split_sheets(n, sizes):
    es, atts = _local_rows(n)
    sheets = build_sheets("2026-11", [], es, atts)
    assert [len(s.rows) for s in sheets] == sizes
    assert [s.index for s in sheets] == list(range(1, len(sizes) + 1))
    assert sum(s.invoice_count for s in sheets) == sum(1 + i % 2 for i in range(n))
    for s in sheets:
        assert s.invoice_count == sum(r.invoice_count for r in s.rows)
    names = [s.filename for s in sheets]
    assert names[:2] == ["科希家报销单_2026-11.xlsx", "科希家报销单_2026-11_2.xlsx"][: len(names)]
    if n == 43:
        assert names[2] == "科希家报销单_2026-11_3.xlsx"
