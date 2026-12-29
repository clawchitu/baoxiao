"""报销单「摘要」按行展开（PR-T，黄总 12/11）：出差行 = 行程名一行 + 每条摘要一行，地区纵向合并；
两种方案：merged（A，日期、金额几列也合并、只写行程总额）、lines（B，黄总定的：日期、金额每行各写各的，
行程名那行写行程起止日期、没写摘要的几笔和补助）。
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
    line_entry_order,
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


@pytest.fixture
def no_merge(monkeypatch):
    """同一天同一条摘要的几笔各占一行（黄总还没答复，开关 MERGE_SAME_DAY_SUMMARY 两种都测）。"""
    monkeypatch.setattr("app.rules.settle.MERGE_SAME_DAY_SUMMARY", False)


def test_details_sorted_by_date_same_day_same_text_merged(monkeypatch):
    """开关打开时：同一天同一条摘要的几笔并成一行，金额相加；按日期排，同一天按录入先后。"""
    monkeypatch.setattr("app.rules.settle.MERGE_SAME_DAY_SUMMARY", True)
    [r] = rows_of(*changsha())
    assert r.title == "出差长沙"
    assert [(d.date.day, d.summary, d.transport, d.entry_ids) for d in r.details] == [
        (8, "打车", D("74.50"), ("e1", "e4")),
        (9, "客户餐", D("0.00"), ("e0",)),
        (10, "售后", D("32.00"), ("e3",)),
    ]
    # 老的一行摘要不变（legacy）
    assert r.summary == "客户餐、打车、售后"


def test_production_does_not_merge_same_day_same_text():
    """黄总 12/11 定：写摘要是想简述这一笔的支出 → 每笔单独一行，同一天同一条摘要也不并。"""
    from app.rules import settle

    assert settle.MERGE_SAME_DAY_SUMMARY is False and settle.LINES_HEAD_TITLE is False


def test_details_one_line_per_entry_when_not_merging(no_merge):
    [r] = rows_of(*changsha())
    assert [(d.date.day, d.summary, d.transport, d.entry_ids) for d in r.details] == [
        (8, "打车", D("46.50"), ("e1",)),
        (8, "打车", D("28.00"), ("e4",)),
        (9, "客户餐", D("0.00"), ("e0",)),
        (10, "售后", D("32.00"), ("e3",)),
    ]
    lines = row_lines(r, "lines")
    assert [(x.date_text, x.summary, x.subtotal) for x in lines[1:3]] == [
        ("12.8", "12.8 打车", D("46.50")),
        ("12.8", "12.8 打车", D("28.00")),
    ]
    assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]


@pytest.mark.parametrize("merge", [True, False])
def test_attachment_order_follows_lines(merge, monkeypatch):
    """报销包的附件编号跟着报销单的行走：先第一行（没写摘要的几笔，按录入先后），再按摘要行的顺序。"""
    monkeypatch.setattr("app.rules.settle.MERGE_SAME_DAY_SUMMARY", merge)
    [r] = rows_of(*changsha())
    assert r.entry_ids == ("e0", "e1", "e2", "e3", "e4", "e5")
    for layout in LAYOUTS:
        assert line_entry_order(r, layout) == ("e2", "e5", "e1", "e4", "e0", "e3")
    assert line_entry_order(r, "legacy") == r.entry_ids


def test_merged_layout():
    [r] = rows_of(*changsha())
    lines = row_lines(r, "merged")
    assert [x.summary for x in lines] == ["出差长沙", "12.8 打车", "12.8 打车", "12.9 客户餐", "12.10 售后"]
    assert lines[0].amounts == r.amounts and lines[0].subtotal == r.subtotal == D("1879.50")
    assert all(x.amounts is None for x in lines[1:])
    assert [x.date_text for x in lines] == ["12.8-12.11", None, None, None, None]


def test_lines_layout_amounts():
    """方案 B：第一行摘要格留空（黄总「第一行摘要不填」），记没写摘要的两笔 + 补助；下面每行写自己的日期和金额。"""
    [r] = rows_of(*changsha())
    lines = row_lines(r, "lines")
    got = [(x.date_text, x.summary, x.amounts) for x in lines]
    assert got == [
        ("12.8-12.11", "", (D("553.00"), D("600.00"), D("0.00"), D("0.00"), D("240.00"))),
        ("12.8", "12.8 打车", (D("46.50"), D("0.00"), D("0.00"), D("0.00"), D("0"))),
        ("12.8", "12.8 打车", (D("28.00"), D("0.00"), D("0.00"), D("0.00"), D("0"))),
        ("12.9", "12.9 客户餐", (D("0.00"), D("0.00"), D("380.00"), D("0.00"), D("0"))),
        ("12.10", "12.10 售后", (D("32.00"), D("0.00"), D("0.00"), D("0.00"), D("0"))),
    ]
    assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]


def test_lines_head_title_switch(monkeypatch):
    monkeypatch.setattr("app.rules.settle.LINES_HEAD_TITLE", True)
    [r] = rows_of(*changsha())
    assert row_lines(r, "lines")[0].summary == "出差长沙"


def test_fold_date_range_spans_folded_days():
    t = Trip("t1", "长沙", dt.date(2026, 12, 1), dt.date(2026, 12, 30), T0)
    entries = [
        Entry(
            f"e{i}",
            "trip",
            dt.date(2026, 12, 1 + i),
            T0 + dt.timedelta(minutes=i),
            trip_id="t1",
            description="售后",
            amt_office=D(1),
        )
        for i in range(25)
    ]
    [r] = rows_of(t, entries)
    lines = row_lines(r, "lines")
    assert len(lines) == ROWS_PER_SHEET
    assert lines[-2].date_text == "12.19"
    assert lines[-1].date_text == "12.20-12.25"
    assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]


def test_production_layout_is_b():
    from app.rules import current_layout

    assert current_layout() == "lines"


def test_trip_without_any_summary_is_one_line():
    t, entries = changsha()
    entries = [x for x in entries if not x.description]
    [r] = rows_of(t, entries)
    assert [(x.summary, x.amounts) for x in row_lines(r, "merged")] == [("出差长沙", r.amounts)]
    assert [(x.summary, x.amounts) for x in row_lines(r, "lines")] == [("", r.amounts)]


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
    assert lines[-1].date_text == ("12.1" if layout == "lines" else None)
    if layout == "lines":
        assert lines[-1].amounts[3] == sum(D(i + 1) for i in range(19, 25))  # type: ignore[index]
        assert sum(x.subtotal for x in lines) == r.subtotal  # type: ignore[misc]
    [sh] = split_sheets("2026-12", [r], layout)
    assert line_count(sh.rows, layout) == ROWS_PER_SHEET


@pytest.mark.parametrize("layout", LAYOUTS)
def test_split_keeps_a_trip_on_one_sheet(layout):
    t, entries = changsha()  # 5 行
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
    assert [line_count(s.rows, layout) for s in sheets] == [19, 5]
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


def xlsx_of(layout, trip, entries):
    [sh] = build_sheets("2026-12", [trip], entries, [], layout=layout)
    return fill_xlsx(TPL, sh, Header("张三", "销售部"), dt.date(2026, 12, 11))


def sheet_xml(layout, trip, entries):
    with zipfile.ZipFile(io.BytesIO(xlsx_of(layout, trip, entries))) as z:
        return z.read("xl/worksheets/sheet1.xml")


@pytest.mark.parametrize("layout", LAYOUTS)
def test_xlsx_changsha(layout):
    xml = sheet_xml(layout, *changsha())
    _, cells = parse_cells(xml)

    def row(r):
        return tuple(cells[f"{c}{r}"][3] for c in "ABCDEFGHI")

    if layout == "merged":
        assert row(4) == ("长沙", "12.8-12.11", "出差长沙", D("1879.5"), D("659.5"), D("600"), D("380"), "-", D("240"))
        for r, text in ((5, "12.8 打车"), (6, "12.8 打车"), (7, "12.9 客户餐"), (8, "12.10 售后")):
            assert row(r) == ("", "", text, "", "", "", "", "", "")
        merged_cols = "ABDEFGHI"
    else:
        assert row(4) == ("长沙", "12.8-12.11", "", D("1393"), D("553"), D("600"), "-", "-", D("240"))
        assert row(5) == ("", "12.8", "12.8 打车", D("46.5"), D("46.5"), "-", "-", "-", "-")
        assert row(6) == ("", "12.8", "12.8 打车", D("28"), D("28"), "-", "-", "-", "-")
        assert row(7) == ("", "12.9", "12.9 客户餐", D("380"), "-", "-", D("380"), "-", "-")
        assert row(8) == ("", "12.10", "12.10 售后", D("32"), D("32"), "-", "-", "-", "-")
        merged_cols = "A"
    assert cells["D25"][3] == D("1879.5") and "J25" not in cells
    assert cells["C28"][3] == "壹仟捌佰柒拾玖元伍角整"
    refs = set(re.findall(rb'<mergeCell ref="([A-Z]+4:[A-Z]+8)"/>', xml))
    assert refs == {f"{c}4:{c}8".encode() for c in merged_cols}
    assert b'<mergeCells count="%d">' % (6 + len(merged_cols)) in xml


def test_xlsx_lines_head_all_zero_writes_dash():
    """方案 B：每笔都写了摘要、当天来回没有补助时，第一行五列都是 0：小计也写「-」（Opus 第 1 轮细节）。"""
    t = Trip("t1", "苏州", dt.date(2026, 12, 5), dt.date(2026, 12, 5), T0)
    es = [Entry("e1", "trip", dt.date(2026, 12, 5), T0, trip_id="t1", description="售后", amt_transport=D("20"))]
    _, cells = parse_cells(sheet_xml("lines", t, es))
    assert tuple(cells[f"{c}4"][3] for c in "ABCDEFGHI") == ("苏州", "12.5", "", "-", "-", "-", "-", "-", "-")
    assert tuple(cells[f"{c}5"][3] for c in "BCDE") == ("12.5", "12.5 售后", D("20"), D("20"))
    assert cells["D25"][3] == D("20")


def full_border_styles_of(xlsx: bytes) -> tuple[dict[str, tuple], set[str]]:
    """(第 4–24 行 A–I 的格, 四边都是细线的样式号)"""
    with zipfile.ZipFile(io.BytesIO(xlsx)) as z:
        styles = z.read("xl/styles.xml").decode()
        _, cells = parse_cells(z.read("xl/worksheets/sheet1.xml"))
    borders = re.findall(
        r"<border\b[\s\S]*?</border>", re.search(r"<borders\b[^>]*>([\s\S]*?)</borders>", styles).group(1)
    )  # type: ignore[union-attr]
    xfs_block = re.search(r'<cellXfs count="(\d+)">([\s\S]*?)</cellXfs>', styles)
    xfs = re.findall(r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>", xfs_block.group(2))  # type: ignore[union-attr]
    assert len(xfs) == int(xfs_block.group(1))  # type: ignore[union-attr]
    full = set()
    for i, xf in enumerate(xfs):
        b = borders[int(re.search(r'borderId="(\d+)"', xf).group(1))]  # type: ignore[union-attr]
        if all(f'<{side} style="thin"' in b for side in ("left", "right", "top", "bottom")):
            full.add(str(i))
    grid = {f"{c}{r}": cells[f"{c}{r}"] for r in range(4, 25) for c in "ABCDEFGHI"}
    return grid, full


@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_detail_cell_has_four_borders(layout):
    """黄总 12/11「第一行右边线框没有」：模板第 4–24 行有的格只有上、左边线（C4、E18 等）。展开的排法下
    明细区每个格四边都有线；字体、数字格式、对齐照模板（只换边框；摘要、地区格另外都打开自动换行，PR-W；
    字号大一档由 test_summary_width 核对，这里不比字体号）。"""
    out = xlsx_of(layout, *changsha())
    grid, full = full_border_styles_of(out)
    missing = sorted(ref for ref, cell in grid.items() if cell[0] not in full)
    assert missing == []
    with zipfile.ZipFile(io.BytesIO(out)) as z, zipfile.ZipFile(io.BytesIO(TPL)) as t:
        new_styles, old_styles = z.read("xl/styles.xml").decode(), t.read("xl/styles.xml").decode()
        _, tpl_cells = parse_cells(t.read("xl/worksheets/sheet1.xml"))
    old_xfs = re.findall(
        r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>",
        re.search(r"<cellXfs[^>]*>([\s\S]*?)</cellXfs>", old_styles).group(1),
    )  # type: ignore[union-attr]
    new_xfs = re.findall(
        r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>",
        re.search(r"<cellXfs[^>]*>([\s\S]*?)</cellXfs>", new_styles).group(1),
    )  # type: ignore[union-attr]
    strip = lambda xf: re.sub(r'\s(borderId|applyBorder|fontId)="\d+"', "", xf)  # noqa: E731
    # 备注格、第 2 行姓名部门格打开了自动换行（PR-X、PR-AA），别的原有样式除字体外一个不动
    wrapped = {int(tpl_cells[ref][0]) for ref in ("C27", "E2")}
    assert [strip(x) for i, x in enumerate(new_xfs[: len(old_xfs)]) if i not in wrapped] == [
        strip(x) for i, x in enumerate(old_xfs) if i not in wrapped
    ]
    for ref, cell in grid.items():
        tpl_style = tpl_cells[ref][0] if ref in tpl_cells else "23"  # E15 模板缺，补上时用 23（和 E14 一样）
        got, want = strip(new_xfs[int(cell[0])]), strip(old_xfs[int(tpl_style)])
        if ref[0] in "AC":
            assert 'wrapText="1"' in got, ref
            got, want = (x.replace(' wrapText="1"', "") for x in (got, want))
        assert got == want, ref


def test_legacy_keeps_template_styles():
    out = xlsx_of("legacy", *changsha())
    with zipfile.ZipFile(io.BytesIO(out)) as z, zipfile.ZipFile(io.BytesIO(TPL)) as t:
        assert z.read("xl/styles.xml") == t.read("xl/styles.xml")
