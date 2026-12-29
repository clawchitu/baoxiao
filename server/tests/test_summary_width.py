"""「摘要」列按文字自动定宽、放不下换行加高；去掉表格框外的核对数字（PR-W，黄总 12/25）。
字号调大一号，列宽行高跟着放大（PR-X，黄总 12/29「生成表格的字号再调大一号」）。"""

from __future__ import annotations

import dataclasses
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


def sheet_xml(descs: list[str], layout="lines", header=Header("测试甲", "测试部")) -> str:  # noqa: B008
    [sh] = month_sheets(descs, layout)
    data = fill_xlsx(TPL, sh, header, dt.date(2026, 12, 25))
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


# 字号调大以后，第 2–29 行都是 18 磅，标题行不动
BASE_HEIGHTS = {1: 25.0} | dict.fromkeys(range(2, 30), 18.0)


def test_text_width_counts_chinese_as_two():
    assert text_width("打车") == 4
    assert text_width("12.8 打车") == 9
    assert text_width("，（") == 4  # 全角标点也是 2
    assert text_width("") == 0
    assert text_width("W@%") == 6  # Mac 宋体里和汉字差不多宽（Opus 第 1 轮）
    assert wrapped_lines("12.15 " + "W" * 20, 40) == 3  # 前缀一行，W 断成两行


def test_short_summaries_keep_template_geometry():
    """都放得下：列宽、打印设置和模板一个字不差；行高一律 18。"""
    xml, tpl = sheet_xml(["打车", "买水"]), tpl_xml()
    for pat in (r"<cols>.*?</cols>", r"<sheetPr>.*?</sheetPr>", r"<pageSetup[^>]*>"):
        assert re.findall(pat, xml) == re.findall(pat, tpl)
    assert heights(xml) == BASE_HEIGHTS
    assert '<pageMargins left="0.5" right="0.5" top="0.5" bottom="0.5" ' in xml


def test_column_grows_to_longest_summary():
    """黄总截图里被截断的那几条：一行放得下，列宽跟着最长的一条走，别的列和行高不变。"""
    descs = ["展会，晚餐和酒水", "南京展会买水", "打车"]
    xml = sheet_xml(descs)
    assert text_width("12.15 展会，晚餐和酒水") == 22
    assert cols(xml)[3] == 29  # 22 × 1.2（12 号字）+ 2，进位
    assert {k: v for k, v in cols(xml).items() if k != 3} == {k: v for k, v in cols(tpl_xml()).items() if k != 3}
    assert heights(xml) == BASE_HEIGHTS


def test_over_cap_wraps_and_only_that_row_grows():
    xml = sheet_xml(["打车", LONG])
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH
    h = heights(xml)
    assert h[6] == X.row_height(wrapped_lines(f"12.15 {LONG}", X.SUMMARY_MAX_WIDTH)) == 52  # 三行
    assert h == BASE_HEIGHTS | {6: 52}
    assert "fitToHeight" not in xml  # 仍是一页


def test_everything_else_in_the_sheet_is_untouched():
    """去掉列宽、行高后，和不做定宽时的工作表完全一样：文字、金额、公式、合并、表头、签字栏都没动。"""
    [sh] = month_sheets(["打车", LONG])
    hdr, day = Header("测试甲", "测试部"), dt.date(2026, 12, 25)
    fitted = X.fill_sheet_xml(tpl_xml(), sh, hdr, day)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(X, "apply_layout", lambda xml, *a: xml)
        plain = X.fill_sheet_xml(tpl_xml(), sh, hdr, day)
    assert fitted != plain
    restored = fitted.replace('<col width="48"', '<col width="15.8796296296296"')
    restored = re.sub(r'(<row r="\d+" ht=")(18|52)"', r'\g<1>16"', restored)
    restored = restored.replace(X.PAGE_MARGINS, '<pageMargins left="0.75" right="0.75" top="1" bottom="1"')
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
    assert wrapped_lines("", 48) == wrapped_lines("打车", 48) == 1
    assert wrapped_lines("字" * 19, 48) == 1  # 正好 38
    assert wrapped_lines("字" * 20, 48) == 2
    assert wrapped_lines("字" * 100, 48) == 6  # 每行按 18 个字算
    # 英文单词不从中间断开：30 + 30 放不进一行；一个词就超宽时才断开
    assert wrapped_lines("a" * 30 + " " + "b" * 30, 48) == 2
    assert wrapped_lines("a" * 100, 48) == 3
    assert wrapped_lines("字" + "a" * 100, 48) == 4  # 超长的词先另起一行


def test_line_breaks_become_spaces():
    """摘要里的换行换成空格：50 个换行不会把行撑高、把列撑到最宽（Opus 第 1 轮）。"""
    xml = sheet_xml(["a\n" * 49 + "b", "第一段\r\n第二段"])
    _, cells = parse_cells(xml)
    assert cells["C5"][3] == "12.15 " + "a " * 49 + "b" and cells["C6"][3] == "12.15 第一段 第二段"
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH and max(heights(xml).values()) <= 52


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
    [sh] = month_sheets([LONG])

    def fill(xml):
        X.fill_sheet_xml(xml, sh, Header("测试甲", "测试部"), dt.date(2026, 12, 25))

    fill(tpl_xml())
    with pytest.raises(ValueError, match="列宽"):
        fill(re.sub(r'<col [^>]*min="3" max="3"/>', "", tpl_xml()))
    with pytest.raises(ValueError, match="第 9 行"):
        fill(tpl_xml().replace('<row r="9" ht="16"', '<row r="9" ht="18"'))
    with pytest.raises(ValueError, match="页边距"):
        fill(tpl_xml().replace('top="1"', 'top="2"'))


# ---- 字号调大一号（PR-X）----


def cell_fonts(data: bytes) -> tuple[dict[str, tuple[str, float, str]], list[str]]:
    """每个格子的（字体, 字号, 别的：颜色、粗细……）；默认样式（第 0 个）的 <xf> 和它的字体。"""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        _, cells = parse_cells(z.read("xl/worksheets/sheet1.xml"))
        styles = z.read("xl/styles.xml").decode()
    fonts = re.findall(r"<font>[\s\S]*?</font>", re.search(r"<fonts[\s\S]*?</fonts>", styles)[0])  # type: ignore[index]
    _, xfs = X._cell_xfs(styles)

    def font(i: int) -> str:
        return fonts[int(re.search(r'fontId="(\d+)"', xfs[i])[1])]  # type: ignore[index]

    def parts(f: str) -> tuple[str, float, str]:
        name, size = re.search(r'<name val="([^"]*)"/>', f), re.search(r'<sz val="([\d.]+)"/>', f)
        assert name and size
        return name[1], float(size[1]), re.sub(r"<scheme [^>]*/>", "", f.replace(name[0], "").replace(size[0], ""))

    return {ref: parts(font(int(c[0]))) for ref, c in cells.items()}, [xfs[0], font(0)]


def test_every_cell_has_the_same_font_and_size():
    """标题宋体 16，别的格都是宋体 12（PR-AA：模板里 9、10、11 磅混用、日期列是 Arial），都比模板大，颜色粗细照旧；
    默认样式不动（列宽单位按它算）；legacy 不变。"""
    [sh], hdr, day = month_sheets(["打车", LONG]), Header("测试甲", "测试部"), dt.date(2026, 12, 29)
    old, old_default = cell_fonts(TPL)
    new, new_default = cell_fonts(fill_xlsx(TPL, sh, hdr, day))
    assert {v[:2] for ref, v in new.items() if not re.fullmatch(r"[A-Z]+1", ref)} == {("宋体", 12)}
    assert new["A1"][:2] == ("宋体", 16)
    # 主题字体（<scheme>）比字体名优先，留着的话 Excel 里数字还是 Calibri（PR #31 Codex 第 1 轮）
    with zipfile.ZipFile(io.BytesIO(fill_xlsx(TPL, sh, hdr, day))) as z:
        styles = z.read("xl/styles.xml").decode()
    used = {int(x) for x in re.findall(r'fontId="(\d+)"', "".join(X._cell_xfs(styles)[1][1:]))}
    fonts = re.findall(r"<font>[\s\S]*?</font>", styles)
    assert used and not any("<scheme" in fonts[i] for i in used)
    assert set(new) == set(old) - {"J25"} | {"E15"}
    for ref in set(new) & set(old):
        assert new[ref][1] > old[ref][1] and new[ref][2] == old[ref][2], ref
    assert new_default == old_default
    assert cell_fonts(fill_xlsx(TPL, month_sheets(["打车"], "legacy")[0], hdr, day))[0] == old


def test_amount_columns_widen_so_numbers_never_become_hashes():
    [sh] = month_sheets(["大额"])
    row = dataclasses.replace(sh.rows[0], details=(), entertain=D("99999999.99"), office=D("99999999.99"))
    sh = dataclasses.replace(sh, rows=(row,) * 3)
    xml = X.fill_sheet_xml(tpl_xml(), sh, Header("测试甲", "测试部"), dt.date(2026, 12, 29))
    w, tpl = cols(xml), cols(tpl_xml())
    assert (w[7], w[8]) == (14.6, 14.6)  # 299999999.97：12 位 × 12/11 + 1.5
    assert w[4] == 14.6  # 合计 600001199.94
    assert (w[1], w[2], w[5], w[9]) == (tpl[1], tpl[2], tpl[5], tpl[9])
    assert re.search(r'<col width="9" [^>]*min="12" max="16384"/>', xml)  # 后面的列还在
    # 只有一列要加宽时，和它共用一个 <col> 的另一列不动
    row = dataclasses.replace(row, entertain=D(10))
    only_h = X.fill_sheet_xml(tpl_xml(), dataclasses.replace(sh, rows=(row,) * 3), Header("甲", "乙"), T0.date())
    assert (cols(only_h)[7], cols(only_h)[8]) == (9, 14.6)


def test_long_region_remark_and_office_label_wrap():
    """字大了更容易放不下的三处：换行，那一行加高。"""
    hdr = Header("测试甲", "测试部", "备" * 100, "办公和耗材费用")
    [sh] = month_sheets(["打车"])
    long_region = dataclasses.replace(sh.rows[0], region="区" * 50)
    data = fill_xlsx(TPL, dataclasses.replace(sh, rows=(long_region,)), hdr, dt.date(2026, 12, 29))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
        _, xfs = X._cell_xfs(z.read("xl/styles.xml").decode())
    _, cells = parse_cells(xml)
    for ref in ("A4", "A5", "A10", "A20", "C27", "H3"):
        assert 'wrapText="1"' in xfs[int(cells[ref][0])], ref
    h = heights(xml)
    assert h[3] == 35 and h[27] == 52
    assert h[4] + h[5] == X.row_height(wrapped_lines("区" * 50, cols(xml)[1])) == 69  # 两行合起来够高
    assert heights(sheet_xml(["打车"], header=Header("测试甲", "测试部", "备注一句", "耗材费用"))) == BASE_HEIGHTS


@pytest.mark.parametrize(
    ("label", "width", "height"),
    [
        ("办公费", 9, 18),
        ("耗材费用", 10.5, 18),
        ("办公用品费", 12.7, 35),
        ("办公费（含耗材）", 12.7, 35),
        ("AB12", 9, 18),
    ],
)
def test_office_label_column_and_row_fit(label, width, height):
    """改名后的表头：4 个字加宽到一行，5–8 个字两行；没改名时列宽不变（PR #31 两路评审第 1 轮）。"""
    xml = sheet_xml(["打车"], header=Header("测试甲", "测试部", "", label))
    w = cols(xml)
    assert (w.get(8, w[7]), heights(xml)[3]) == (width, height)  # 没改时 G、H 共用一个 <col>
    assert w[7] == 9  # 和它共用一个 <col> 的招待费列不动


def test_long_name_and_dept_wrap():
    """第 2 行：姓名、部门长了换行、加高，不会被旁边的格盖住。"""
    [sh] = month_sheets(["打车"])
    data = fill_xlsx(TPL, sh, Header("张" * 13, "华东区域市场营销部"), dt.date(2026, 12, 29))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
        _, xfs = X._cell_xfs(z.read("xl/styles.xml").decode())
    _, cells = parse_cells(xml)
    assert all('wrapText="1"' in xfs[int(cells[ref][0])] for ref in ("A2", "E2"))
    assert heights(xml) == BASE_HEIGHTS | {2: 35}
    # 里面敲了换行的换成空格（PR #31 Codex 第 2 轮）
    xml = sheet_xml(["打车"], header=Header("张\n三", "华东\n市场"))
    _, cells = parse_cells(xml)
    assert (cells["A2"][3], cells["E2"][3], heights(xml)) == ("员工姓名：张 三", "华东 市场", BASE_HEIGHTS)


def test_remark_with_many_line_breaks_stays_visible():
    """备注敲 22 个以内的换行原样；再多行高会超过 Excel 上限，换行改成空格，一个字不少。"""

    def remark(text):
        xml = sheet_xml(["打车"], header=Header("测试甲", "测试部", text))
        return parse_cells(xml)[1]["C27"][3], heights(xml)[27]

    assert remark("\n".join("一" * 22)) == ("\n".join("一" * 22), 18 + 21 * 17)
    assert remark("\n".join("一" * 22) + "长" * 57)[1] <= X.MAX_ROW_HEIGHT
    assert remark("\n".join("一" * 25)) == (" ".join("一" * 25), 35)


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
    assert cols(xml)[3] == X.SUMMARY_MAX_WIDTH and max(heights(xml).values()) == 52
    assert 'r="J25"' not in xml
