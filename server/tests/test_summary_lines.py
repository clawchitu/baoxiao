"""报销单「摘要」按行展开（PR-T，黄总 12/11）：出差行 = 行程名一行 + 每条摘要一行，地区、日期纵向合并；
金额两种方案：merged（A，金额几列也合并、只写行程总额）、lines（B，每行各记各的，行程名那行记没写摘要的几笔和补助）。
"""

from __future__ import annotations

import datetime as dt
import io
import random
import re
import zipfile
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.export.xlsx import fill_xlsx
from app.rules import (
    ROWS_PER_SHEET,
    Entry,
    Header,
    Trip,
    build_rows,
    build_sheets,
    line_count,
    row_lines,
    split_sheets,
    trip_title,
)
from tests.golden.compare import parse_cells

TPL = (Path(__file__).resolve().parents[2] / "templates" / "科希家报销单模板.xlsx").read_bytes()
T0 = dt.datetime(2026, 12, 1, 9)
LAYOUTS = ("merged", "lines")


def changsha():
    """长沙那个例子：12.8–12.11 出差长沙，四笔有摘要、两笔没写摘要。录入顺序故意和日期不一样。"""
    t = Trip("t1", "长沙", dt.date(2026, 12, 8), dt.date(2026, 12, 11), T0)
    n = iter(range(100))

    def e(day, desc="", **amts):
        i = next(n)
        kw = {k: D(v) for k, v in amts.items()}
        return Entry(
            f"e{i}", "trip", dt.date(2026, 12, day), T0 + dt.timedelta(minutes=i), trip_id="t1", description=desc, **kw
        )

    entries = [
        e(9, "客户餐", amt_entertain="380"),
        e(8, "打车", amt_transport="46.5"),
        e(8, "", amt_transport="553"),  # 去程高铁，没写摘要
        e(10, "售后", amt_transport="32"),
        e(8, "打车", amt_transport="28"),  # 同一天同一条摘要：并成一条
        e(9, "", amt_lodging="600"),  # 住宿，没写摘要
    ]
    return t, entries


def rows_of(trip, entries, month="2026-12"):
    return build_rows(month, [trip], entries, [])


def test_trip_title():
    assert trip_title("长沙") == "出差长沙"
    assert trip_title(" 出差乙地 ") == "出差乙地"


def test_details_sorted_by_date_same_day_same_text_merged():
    [r] = rows_of(*changsha())
    assert r.title == "出差长沙"
    assert [(d.date.day, d.summary) for d in r.details] == [(8, "打车"), (9, "客户餐"), (10, "售后")]
    assert r.details[0].transport == D("74.50")
    # 老的一行摘要不变（legacy）
    assert r.summary == "客户餐、打车、售后"


def test_merged_layout():
    [r] = rows_of(*changsha())
    lines = row_lines(r, "merged")
    assert [x.summary for x in lines] == ["出差长沙", "12.8 打车", "12.9 客户餐", "12.10 售后"]
    assert lines[0].amounts == r.amounts and lines[0].subtotal == r.subtotal == D("1879.50")
    assert all(x.amounts is None for x in lines[1:])


def test_lines_layout_amounts():
    [r] = rows_of(*changsha())
    lines = row_lines(r, "lines")
    got = [(x.summary, x.amounts) for x in lines]
    assert got == [
        ("出差长沙", (D("553.00"), D("600.00"), D("0.00"), D("0.00"), D("240.00"))),  # 没写摘要的两笔 + 3 晚补助
        ("12.8 打车", (D("74.50"), D("0.00"), D("0.00"), D("0.00"), D("0"))),
        ("12.9 客户餐", (D("0.00"), D("0.00"), D("380.00"), D("0.00"), D("0"))),
        ("12.10 售后", (D("32.00"), D("0.00"), D("0.00"), D("0.00"), D("0"))),
    ]
    assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]


def test_trip_without_any_summary_is_one_line_with_title():
    t, entries = changsha()
    entries = [x for x in entries if not x.description]
    [r] = rows_of(t, entries)
    for layout in LAYOUTS:
        lines = row_lines(r, layout)
        assert [(x.summary, x.amounts) for x in lines] == [("出差长沙", r.amounts)]


def test_local_and_subsidy_only_rows_unchanged():
    t = Trip("t1", "长沙", dt.date(2026, 12, 8), dt.date(2026, 12, 11), T0)
    local = Entry("e1", "local", dt.date(2026, 12, 3), T0, client="客户丙", amt_entertain=D("40"), description="接待")
    rows = build_rows("2026-12", [t], [local], [])
    assert sorted(r.kind for r in rows) == ["local", "subsidy_only"]
    for layout in (*LAYOUTS, "legacy"):
        for r in rows:
            assert [(x.summary, x.amounts) for x in row_lines(r, layout)] == [(r.summary, r.amounts)]


def test_legacy_is_one_line_per_row():
    [r] = rows_of(*changsha())
    assert [(x.summary, x.amounts) for x in row_lines(r, "legacy")] == [("客户餐、打车、售后", r.amounts)]


def test_unknown_layout_rejected():
    [r] = rows_of(*changsha())
    with pytest.raises(ValueError):
        row_lines(r, "boss")  # type: ignore[arg-type]


def many_details(n: int):
    t = Trip("t1", "长沙", dt.date(2026, 12, 1), dt.date(2026, 12, 2), T0)
    entries = [
        Entry(
            f"e{i}",
            "trip",
            dt.date(2026, 12, 1),
            T0 + dt.timedelta(minutes=i),
            trip_id="t1",
            description=f"第{i}条",
            amt_office=D(i + 1),
        )
        for i in range(n)
    ]
    return t, entries


@pytest.mark.parametrize("layout", LAYOUTS)
def test_too_many_summaries_folded_into_one_sheet(layout):
    [r] = rows_of(*many_details(25))
    lines = row_lines(r, layout)
    assert len(lines) == ROWS_PER_SHEET
    assert lines[-1].summary == "；".join(f"12.1 第{i}条" for i in range(19, 25))
    if layout == "lines":
        assert lines[-1].amounts[3] == sum(D(i + 1) for i in range(19, 25))  # type: ignore[index]
        assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]
    [sh] = split_sheets("2026-12", [r], layout)
    assert line_count(sh.rows, layout) == ROWS_PER_SHEET


@pytest.mark.parametrize("layout", LAYOUTS)
def test_split_keeps_a_trip_on_one_sheet(layout):
    t, entries = changsha()  # 4 行
    locals_ = [
        Entry(
            f"l{i}",
            "local",
            dt.date(2026, 12, 1 + i % 28),
            T0 - dt.timedelta(hours=1, minutes=-i),
            client=f"客户{i}",
            amt_office=D(10),
        )
        for i in range(19)
    ]
    rows = build_rows("2026-12", [t], [*locals_, *entries], [])
    sheets = split_sheets("2026-12", rows, layout)
    assert [len(s.rows) for s in sheets] == [19, 1]  # 19 + 4 > 21：整个行程挪到第二张
    assert [line_count(s.rows, layout) for s in sheets] == [19, 4]
    assert all(s.layout == layout for s in sheets)


def random_entries(rng: random.Random):
    trips = [Trip(f"t{i}", f"地{i}", dt.date(2026, 12, 1 + i), dt.date(2026, 12, 3 + i), T0) for i in range(3)]
    entries = []
    for j in range(rng.randint(0, 60)):
        t = rng.choice(trips)
        cat = rng.choice(["amt_transport", "amt_lodging", "amt_entertain", "amt_office"])
        entries.append(
            Entry(
                f"e{j}",
                "trip",
                t.start_date + dt.timedelta(days=rng.randint(0, 2)),
                T0 + dt.timedelta(seconds=j),
                trip_id=t.id,
                description=rng.choice(["", "", "打车", "餐", "售后", f"杂{j % 5}"]),
                **{cat: D(rng.randint(1, 99999)) / 100},
            )
        )
    return trips, entries


@pytest.mark.parametrize("layout", LAYOUTS)
def test_random_amounts_preserved(layout):
    """随机造：每张表不超过 21 行、行程不拆开、每一列的数加起来和一行一个行程时一样。"""
    rng = random.Random(20261211)
    for _ in range(300):
        trips, entries = random_entries(rng)
        rows = build_rows("2026-12", trips, entries, [])
        sheets = split_sheets("2026-12", rows, layout)
        assert [r for s in sheets for r in s.rows] == rows
        for s in sheets:
            assert line_count(s.rows, layout) <= ROWS_PER_SHEET
        for r in rows:
            lines = row_lines(r, layout)
            for i in range(5):
                assert sum((x.amounts[i] for x in lines if x.amounts is not None), D(0)) == r.amounts[i]


def sheet_xml(layout, trip, entries):
    [sh] = build_sheets("2026-12", [trip], entries, [], layout=layout)
    out = fill_xlsx(TPL, sh, Header("张三", "销售部"), dt.date(2026, 12, 11))
    with zipfile.ZipFile(io.BytesIO(out)) as z:
        return z.read("xl/worksheets/sheet1.xml")


@pytest.mark.parametrize("layout", LAYOUTS)
def test_xlsx_changsha(layout):
    xml = sheet_xml(layout, *changsha())
    _, cells = parse_cells(xml)

    def row(r):
        return tuple(cells[f"{c}{r}"][3] for c in "ABCDEFGHI")

    if layout == "merged":
        assert row(4) == ("长沙", "12.8-12.11", "出差长沙", D("1879.5"), D("659.5"), D("600"), D("380"), "-", D("240"))
        for r, text in ((5, "12.8 打车"), (6, "12.9 客户餐"), (7, "12.10 售后")):
            assert row(r) == ("", "", text, "", "", "", "", "", "")
        merged_cols = "ABDEFGHI"
    else:
        assert row(4) == ("长沙", "12.8-12.11", "出差长沙", D("1393"), D("553"), D("600"), "-", "-", D("240"))
        assert row(5) == ("", "", "12.8 打车", D("74.5"), D("74.5"), "-", "-", "-", "-")
        assert row(6) == ("", "", "12.9 客户餐", D("380"), "-", "-", D("380"), "-", "-")
        assert row(7) == ("", "", "12.10 售后", D("32"), D("32"), "-", "-", "-", "-")
        merged_cols = "AB"
    assert cells["D25"][3] == D("1879.5")
    refs = set(re.findall(rb'<mergeCell ref="([A-Z]+4:[A-Z]+7)"/>', xml))
    assert refs == {f"{c}4:{c}7".encode() for c in merged_cols}
    assert b'<mergeCells count="%d">' % (6 + len(merged_cols)) in xml
