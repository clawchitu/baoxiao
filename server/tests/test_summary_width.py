"""「摘要」列按文字自动定宽、放不下换行加高；去掉表格框外的核对数字（PR-W，黄总 12/25）。"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.export import xlsx as X
from app.export.xlsx import fill_xlsx, fit_summary, text_width, wrapped_lines
from app.rules import Entry, Header, Sheet, Trip, build_sheets
from tests.golden.compare import parse_cells

from .ledger_helpers import new_trip, trip_entry
from .test_settle import MONTH, download, generated, set_header, unzip

TPL = (Path(__file__).resolve().parents[2] / "templates" / "科希家报销单模板.xlsx").read_bytes()
T0 = dt.datetime(2026, 12, 1, 9)
LONG = "展会晚餐和客户交流用餐，含酒水、停车费以及第二天早上的布展物料搬运费"  # 34 个字


def month_sheets(descs: list[str], layout="lines") -> list[Sheet]:
    t = Trip("t1", "南京", dt.date(2026, 12, 15), dt.date(2026, 12, 18), T0)
    entries = [
        Entry(
            f"e{i}", "trip", dt.date(2026, 12, 15), T0 + dt.timedelta(minutes=i),
            trip_id="t1", description=d, amt_entertain=D(10),
        )
        for i, d in enumerate(descs)
    ]  # fmt: skip
    return build_sheets("2026-12", [t], entries, [], layout=layout)


def sheet_xml(descs: list[str], layout="lines") -> str:
    [sh] = month_sheets(descs, layout)
    data = fill_xlsx(TPL, sh, Header("测试甲", "测试部"), dt.date(2026, 12, 25))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("xl/worksheets/sheet1.xml").decode()


def tpl_xml() -> str:
    with zipfile.ZipFile(io.BytesIO(TPL)) as z:
        return z.read("xl/worksheets/sheet1.xml").decode()


def cols(xml: str) -> dict[int, float]:
    """列号 → 宽度"""
    out = {}
    for m in re.finditer(r'<col width="([\d.]+)"[^>]*min="(\d+)" max="(\d+)"/>', xml):
        out[int(m[2])] = float(m[1])
    return out


def heights(xml: str) -> dict[int, float]:
    return {int(m[1]): float(m[2]) for m in re.finditer(r'<row r="(\d+)" ht="([\d.]+)"', xml)}


def test_text_width_counts_chinese_as_two():
    assert text_width("打车") == 4
    assert text_width("12.8 打车") == 9
    assert text_width("，（") == 4  # 全角标点也是 2
    assert text_width("") == 0
    assert text_width("W@%") == 6  # Mac 宋体里和汉字差不多宽（Opus 第 1 轮）
    assert wrapped_lines("12.15 " + "W" * 20, 40) == 3  # 前缀一行，W 断成两行


def test_short_summaries_keep_template_geometry():
    """都放得下：列宽、行高、打印设置和模板一个字不差。"""
    xml, tpl = sheet_xml(["打车", "客户餐"]), tpl_xml()
    for pat in (r"<cols>.*?</cols>", r"<row [^>]*>", r"<sheetPr>.*?</sheetPr>", r"<pageSetup[^>]*>"):
        assert re.findall(pat, xml) == re.findall(pat, tpl)


def test_column_grows_to_longest_summary():
    """黄总截图里被截断的那几条：一行放得下，列宽跟着最长的一条走，别的列和行高不变。"""
    descs = ["展会，晚餐和酒水", "南京展会买水", "打车"]
    xml = sheet_xml(descs)
    want = text_width("12.15 展会，晚餐和酒水") + X.SUMMARY_PADDING
    assert cols(xml)[3] == want == 24
    assert {k: v for k, v in cols(xml).items() if k != 3} == {k: v for k, v in cols(tpl_xml()).items() if k != 3}
    assert heights(xml) == heights(tpl_xml())


def test_over_cap_wraps_and_only_that_row_grows():
    xml = sheet_xml(["打车", LONG])
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH
    h, tpl = heights(xml), heights(tpl_xml())
    assert h[6] == X.row_height(wrapped_lines(f"12.15 {LONG}", X.SUMMARY_MAX_WIDTH)) == 46  # 三行
    assert {k: v for k, v in h.items() if k != 6} == {k: v for k, v in tpl.items() if k != 6}
    assert "fitToHeight" not in xml  # 仍是一页


def test_everything_else_in_the_sheet_is_untouched():
    """去掉列宽、行高后，和不做定宽时的工作表完全一样：文字、金额、公式、合并、表头、签字栏都没动。"""
    [sh] = month_sheets(["打车", LONG])
    hdr, day = Header("测试甲", "测试部"), dt.date(2026, 12, 25)
    fitted = X.fill_sheet_xml(tpl_xml(), sh, hdr, day)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(X, "apply_summary_fit", lambda xml, texts: xml)
        plain = X.fill_sheet_xml(tpl_xml(), sh, hdr, day)
    assert fitted != plain
    restored = fitted.replace('<col width="40"', '<col width="15.8796296296296"').replace(
        '<row r="6" ht="46"', '<row r="6" ht="16"'
    )
    assert restored == plain


@pytest.mark.parametrize("n", [1, 20])
def test_wrap_enabled_on_every_summary_cell(n):
    """模板第 17–24 行的摘要格没开自动换行：写到下半张表也要换行。"""
    [sh] = month_sheets([LONG] * n)
    data = fill_xlsx(TPL, sh, Header("测试甲", "测试部"), dt.date(2026, 12, 25))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        _, cells = parse_cells(z.read("xl/worksheets/sheet1.xml"))
        block = re.search(r"<cellXfs[^>]*>([\s\S]*?)</cellXfs>", z.read("xl/styles.xml").decode())[1]  # type: ignore[index]
    xfs = re.findall(r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>", block)
    assert all('wrapText="1"' in xfs[int(cells[f"C{r}"][0])] for r in range(4, 25))


def test_wrapped_lines():
    assert wrapped_lines("", 40) == wrapped_lines("打车", 40) == 1
    assert wrapped_lines("字" * 19, 40) == 1  # 正好 38
    assert wrapped_lines("字" * 20, 40) == 2
    assert wrapped_lines("字" * 100, 40) == 6  # 每行按 18 个字算
    # 英文单词不从中间断开：30 + 30 放不进一行；一个词就超宽时才断开
    assert wrapped_lines("a" * 30 + " " + "b" * 30, 40) == 2
    assert wrapped_lines("a" * 100, 40) == 3
    assert wrapped_lines("字" + "a" * 100, 40) == 4  # 超长的词先另起一行


def test_line_breaks_become_spaces():
    """摘要里的换行换成空格：50 个换行不会把行撑高、把列撑到最宽（Opus 第 1 轮）。"""
    xml = sheet_xml(["a\n" * 49 + "b", "第一段\r\n第二段"])
    _, cells = parse_cells(xml)
    assert cells["C5"][3] == "12.15 " + "a " * 49 + "b" and cells["C6"][3] == "12.15 第一段 第二段"
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH and max(heights(xml).values()) <= 46


def test_many_long_rows_may_use_more_pages_but_stay_one_page_wide():
    xml = sheet_xml(["长" * 100] * 20)
    assert '<pageSetUpPr fitToPage="1"/>' in xml
    assert re.search(r'<pageSetup fitToHeight="0" [^>]*orientation="landscape" paperSize="9"', xml)
    assert "fitToWidth" not in xml  # 默认就是一页宽
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH


def test_folded_row_never_exceeds_excel_row_limit():
    """一个行程 40 条满长的摘要：多出来的并进最后一行，行高到 Excel 上限就把列放宽，字仍然都看得见。"""
    [sh] = month_sheets(["长" * 100] * 40)
    texts = [x.summary for r in sh.rows for x in X.row_lines(r, "lines")]
    width, hs = fit_summary(texts)
    assert X.SUMMARY_MAX_WIDTH < width <= X.MAX_COL_WIDTH and max(hs) <= X.MAX_ROW_HEIGHT
    assert max(hs) == max(X.row_height(wrapped_lines(t, width)) for t in texts)  # 没有被硬截到 409


def test_legacy_layout_untouched():
    for pat in (r"<cols>.*?</cols>", r"<row [^>]*>"):
        assert re.findall(pat, sheet_xml([LONG], "legacy")) == re.findall(pat, tpl_xml())


def test_template_change_is_reported():
    with pytest.raises(ValueError, match="摘要列"):
        X.apply_summary_fit(tpl_xml().replace('min="3" max="3"', 'min="3" max="4"'), [LONG])


def test_no_check_number_outside_the_frame():
    """黄总 12/25：合计行右边、表格框外那个数字去掉。J 列往右不再有任何内容；
    合计、总计、大写照旧（公式在、缓存值对）。"""
    xml = sheet_xml(["打车", LONG])
    _, cells, tpl_cells = *parse_cells(xml), parse_cells(tpl_xml())[1]
    outside = {ref: c for ref, c in cells.items() if ref[0] > "I"}
    assert "J25" not in outside and all(c[2] is None and c[3] == "" for c in outside.values())
    assert not re.search(r"<f>[^<]*\bJ\d", xml)  # 没有公式还引用 J 列
    assert cells["D25"][3] == D("260") and cells["A28"][3] == "总计：260.00"
    assert cells["C28"][3] == "贰佰陆拾元整"
    for ref in ("D25", "E25", "F25", "G25", "H25", "I25", "A28", "C28"):
        assert cells[ref][2] and cells[ref][2] == tpl_cells[ref][2], ref  # 公式一个字不差


def test_xlsx_in_zip_is_the_same_file(user_a):
    """单独下载的 Excel 和报销包里的是同一份，都定了宽、都没有框外的数字。"""
    c = user_a.client
    set_header(c)
    trip = new_trip(c)
    trip_entry(c, trip["id"], description=LONG)
    s = generated(c)
    alone = download(c, s["id"], "xlsx").content
    assert unzip(download(c, s["id"]).content)[f"科希家报销单_{MONTH}.xlsx"] == alone
    with zipfile.ZipFile(io.BytesIO(alone)) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH and max(heights(xml).values()) == 46
    assert 'r="J25"' not in xml
