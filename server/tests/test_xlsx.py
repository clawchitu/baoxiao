"""主报销单 xlsx 填空（design.md 第 6 节；plan.md L1）。比对以 XML 解析为准。"""

from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.export.xlsx import fill_sheet_xml, fill_xlsx, num_text, xml_text
from app.rules import Entry, Header, Row, Sheet, Trip, build_sheets
from tests.golden.compare import parse_cells

TEMPLATE = Path(__file__).resolve().parents[2] / "templates" / "科希家报销单模板.xlsx"
TPL = TEMPLATE.read_bytes()
SHEET = "xl/worksheets/sheet1.xml"
TODAY = dt.date(2026, 12, 3)
T0 = dt.datetime(2026, 11, 1, 9)


def row(region="甲", t="0", lo="0", e="0", o="0", s="0", summary="", inv=0, kind="local"):
    return Row(kind, region, "11.1", summary, D(t), D(lo), D(e), D(o), D(s), (), inv)  # type: ignore[arg-type]


def sheet(*rows: Row) -> Sheet:
    return Sheet("2026-11", 1, tuple(rows))


def cells_of(xlsx: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(xlsx)) as z:
        return parse_cells(z.read(SHEET))[1]


def test_other_parts_byte_identical_same_order_and_compression():
    out = fill_xlsx(TPL, sheet(row(t="1")), Header("王小明", "市场部"), TODAY)
    with zipfile.ZipFile(io.BytesIO(TPL)) as a, zipfile.ZipFile(io.BytesIO(out)) as b:
        ia, ib = a.infolist(), b.infolist()
        assert [i.filename for i in ia] == [i.filename for i in ib]
        for x, y in zip(ia, ib, strict=True):
            assert (x.compress_type, x.date_time, x.external_attr) == (y.compress_type, y.date_time, y.external_attr)
            if x.filename == "xl/workbook.xml":
                # 只有工作表名从模板的 202601 换成结算月（PR-N，对齐黄总 11 月样例）
                assert b.read(y) == a.read(x).replace(b'name="202601"', b'name="202611"')
                assert a.read(x).count(b'name="202601"') == 1
            elif x.filename != SHEET:
                assert a.read(x) == b.read(y), x.filename
        assert b.testzip() is None
        ET.fromstring(b.read(SHEET))  # 是合法 XML


def test_header_and_row_cells():
    s = sheet(
        row("苏州", t="153.5", lo="450", s="240", summary="高铁、住宿", inv=2, kind="trip"),
        row("甲公司", e="0.05", inv=1),
    )
    c = cells_of(fill_xlsx(TPL, s, Header("王小明", "市场部", "本月备注"), TODAY))
    assert c["A2"] == ("5", "inlineStr", None, "员工姓名：王小明")
    assert c["C2"] == ("5", "inlineStr", None, "26-12-03")
    assert c["E2"] == ("5", "inlineStr", None, "市场部")
    assert c["H2"] == ("6", "inlineStr", None, "3张")
    assert c["C27"] == ("51", "inlineStr", None, "本月备注")
    # 第 4 行：样式号保留模板的
    assert c["A4"] == ("14", "inlineStr", None, "苏州")
    assert c["B4"] == ("15", "inlineStr", None, "11.1")
    assert c["C4"] == ("16", "inlineStr", None, "高铁、住宿")
    assert c["D4"] == ("17", "n", None, D("843.5"))
    assert c["E4"] == ("17", "n", None, D("153.5"))
    assert c["F4"] == ("14", "n", None, D("450"))
    assert c["G4"] == ("18", "inlineStr", None, "-")
    assert c["H4"] == ("19", "inlineStr", None, "-")
    assert c["I4"] == ("18", "n", None, D("240"))
    assert c["I5"] == ("18", "inlineStr", None, "-")
    assert c["G5"][3] == D("0.05")


def test_no_remark_leaves_c27_blank():
    c = cells_of(fill_xlsx(TPL, sheet(row(t="1")), Header("王小明", "市场部"), TODAY))
    assert c["C27"] == ("51", "n", None, "")


def test_numbers_normalized():
    assert [num_text(D(x)) for x in ("450.00", "418.50", "0", "0.00", "100", "0.05", "12345678.9")] == [
        "450", "418.5", "0", "0", "100", "0.05", "12345678.9",
    ]  # fmt: skip
    xml = fill_xlsx(TPL, sheet(row(t="450.00", lo="418.50")), Header("a", "b"), TODAY)
    raw = zipfile.ZipFile(io.BytesIO(xml)).read(SHEET).decode()
    assert '<c r="E4" s="17"><v>450</v></c>' in raw
    assert '<c r="F4" s="14"><v>418.5</v></c>' in raw
    assert '<c r="D4" s="17"><v>868.5</v></c>' in raw


def test_formula_cache_values_and_formulas_kept():
    """L1：D25–J25、A28、C28 的公式原样保留，写上缓存值；字符串结果带 t="str"。"""
    s = sheet(row(t="100", s="160", kind="trip"), row(e="58.5", o="0.05"), row(lo="100"))
    out = fill_xlsx(TPL, s, Header("a", "b"), TODAY)
    tpl_cells = cells_of(TPL)
    c = cells_of(out)
    expect = {"D": "418.55", "E": "100", "F": "100", "G": "58.5", "H": "0.05", "I": "160", "J": "418.55"}
    for col, v in expect.items():
        ref = f"{col}25"
        assert c[ref] == (tpl_cells[ref][0], "n", tpl_cells[ref][2], D(v)), ref
    assert c["A28"] == ("29", "str", tpl_cells["A28"][2], "总计：418.55")
    assert c["C28"] == ("52", "str", tpl_cells["C28"][2], "肆佰壹拾捌元伍角伍分")
    raw = zipfile.ZipFile(io.BytesIO(out)).read(SHEET).decode()
    tpl_raw = zipfile.ZipFile(io.BytesIO(TPL)).read(SHEET).decode()
    for f in re.findall(r"<f>[\s\S]*?</f>", tpl_raw):
        assert f in raw
    assert 'fullCalcOnLoad="1"' in zipfile.ZipFile(io.BytesIO(out)).read("xl/workbook.xml").decode()


def test_zero_total_cache():
    c = cells_of(fill_xlsx(TPL, sheet(), Header("a", "b"), TODAY))
    assert c["D25"][3] == 0 and c["J25"][3] == 0
    assert c["A28"][1:] == ("str", c["A28"][2], "总计：0.00")
    assert c["C28"][1] == "str" and c["C28"][3] == ""
    assert c["H2"][3] == "0张"


def test_e15_inserted_in_column_order_with_e14_style():
    """模板第 15 行没有 E 列（刻意差异，见 xlsx.py 文档）：第 12 行的交通费要写进 E15 并计入 E25。"""
    rows = [row(f"客户{i}", t="1") for i in range(11)] + [row("第12行", t="77.7")]
    out = fill_xlsx(TPL, sheet(*rows), Header("a", "b"), TODAY)
    raw = zipfile.ZipFile(io.BytesIO(out)).read(SHEET).decode()
    r15 = re.search(r'<row r="15"[^>]*>([\s\S]*?)</row>', raw).group(1)
    assert re.findall(r'<c r="([A-Z]+)15"', r15) == list("ABCDEFGHIJK")
    assert '<c r="E15" s="23"><v>77.7</v></c>' in r15
    c = cells_of(out)
    assert c["E14"][0] == "23"
    assert c["E25"][3] == D("88.7")
    # 第 12 行交通费为 0 时写 `-`
    rows[-1] = row("第12行", e="5")
    c = cells_of(fill_xlsx(TPL, sheet(*rows), Header("a", "b"), TODAY))
    assert c["E15"] == ("23", "inlineStr", None, "-")


def test_e15_absent_when_fewer_rows():
    raw = zipfile.ZipFile(io.BytesIO(fill_xlsx(TPL, sheet(row(t="1")), Header("a", "b"), TODAY))).read(SHEET)
    assert b'r="E15"' not in raw


def test_other_missing_cell_raises():
    tpl_xml = zipfile.ZipFile(io.BytesIO(TPL)).read(SHEET).decode()
    broken = tpl_xml.replace('<c r="E14" s="23" t="n"></c>', "")
    rows = [row(t="1") for _ in range(11)]
    with pytest.raises(ValueError, match="E14"):
        fill_sheet_xml(broken, sheet(*rows), Header("a", "b"), TODAY)


def test_xml_escape_and_illegal_chars():
    assert xml_text('a&b<c>"d"') == "a&amp;b&lt;c&gt;&quot;d&quot;"
    assert xml_text("x\x00\x01\x08\x0b\x0c\x1f￾￿y") == "xy"
    assert xml_text("a\tb\nc\rd") == "a\tb\nc\rd"
    assert xml_text("\ud800z") == "z"  # 孤立代理项
    s = sheet(row('上海<浦东>&"新区"', t="1", summary="票&餐\x01<早>"))
    out = fill_xlsx(TPL, s, Header("李&<雷>", "研\x02发", "备注 & <a>"), TODAY)
    c = cells_of(out)  # 能解析 = 转义正确
    assert c["A4"][3] == '上海<浦东>&"新区"'
    assert c["C4"][3] == "票&餐<早>"
    assert c["A2"][3] == "员工姓名：李&<雷>"
    assert c["E2"][3] == "研发"
    assert c["C27"][3] == "备注 & <a>"


def test_leading_trailing_space_preserved():
    out = fill_xlsx(TPL, sheet(row(t="1")), Header("a", "b", "  前后有空格 "), TODAY)
    raw = zipfile.ZipFile(io.BytesIO(out)).read(SHEET).decode()
    assert '<t xml:space="preserve">  前后有空格 </t>' in raw


def test_more_than_21_rows_rejected():
    with pytest.raises(ValueError):
        fill_xlsx(TPL, sheet(*[row(t="1")] * 22), Header("a", "b"), TODAY)


def test_end_to_end_with_rules():
    trips = [Trip("t1", "杭州", dt.date(2026, 10, 30), dt.date(2026, 11, 2), T0)]
    es = [Entry("e1", "trip", dt.date(2026, 11, 2), T0, trip_id="t1", amt_transport=D("96.5"), description="高铁")]
    [s] = build_sheets("2026-11", trips, es, [])
    c = cells_of(fill_xlsx(TPL, s, Header("王小明", "市场部"), TODAY))
    # PR-T 方案 B：第一行（摘要留空）记补助，「11.2 高铁」单独一行记这一笔
    assert (c["B4"][3], c["C4"][3], c["D4"][3], c["I4"][3]) == ("10.30-11.2", "", D("240"), D("240"))
    assert (c["B5"][3], c["C5"][3], c["D5"][3], c["E5"][3]) == ("11.2", "11.2 高铁", D("96.5"), D("96.5"))
    assert c["D25"][3] == D("336.5")
    assert c["C28"][3] == "叁佰叁拾陆元伍角整"
