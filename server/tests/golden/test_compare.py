"""比对工具自己的测试：确认它真能抓到差异，豁免项只有那三类。"""

from __future__ import annotations

import io
import re
import zipfile

import pytest

from . import scenarios
from .compare import compare_xlsx
from .original import Original
from .test_golden import new_xlsx

SHEET = "xl/worksheets/sheet1.xml"


def rewrite(xlsx: bytes, name: str, fn) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info)
            dst.writestr(info, fn(data) if info.filename == name else data)
    return out.getvalue()


def make_pair(tmp_path, make, month="2026-11", index=0):
    sc = make()
    orig = Original(tmp_path, scenarios.TODAY)
    orig.load(sc)
    return orig.settle(month), new_xlsx(sc, month)[index]


@pytest.fixture
def pair(tmp_path):
    sc = scenarios.cross_month_return_month_empty()
    orig = Original(tmp_path, scenarios.TODAY)
    orig.load(sc)
    return orig.settle("2026-11"), new_xlsx(sc, "2026-11")[0]


def test_identical_passes(pair):
    assert compare_xlsx(*pair) == []


@pytest.mark.parametrize(
    ("name", "old", "new", "expect"),
    [
        (SHEET, b"<t>11.20</t>", b"<t>11.21</t>", "明细行不同"),  # 明细文字
        (SHEET, b"<v>300</v>", b"<v>300.01</v>", "明细行不同"),  # 明细数字
        (SHEET, b'<c r="D5" s="22">', b'<c r="D5" s="25">', "D5 样式号不同"),
        (SHEET, b"<t>0\xe5\xbc\xa0</t>", b"<t>1\xe5\xbc\xa0</t>", "H2 不同"),  # 0张 → 1张
        (SHEET, b"SUM(D4:D24)", b"SUM(D4:D23)", "D25 样式或公式不同"),
        (SHEET, b'<mergeCell ref="A29:I29"/>', b"", "sheetData 之外"),
        (SHEET, b'<row r="7" ht="16"', b'<row r="7" ht="17"', "行属性不同"),
        ("xl/styles.xml", b"<", b"< ", "部件 xl/styles.xml 字节不同"),
        (SHEET, "跨月行程补贴".encode(), "出差补贴".encode(), "明细行不同"),
    ],
)
def test_detects_difference(pair, name, old, new, expect):
    orig, mine = pair
    diffs = compare_xlsx(orig, rewrite(mine, name, _sub(old, new)))
    assert any(expect in d for d in diffs), diffs


def _sub(old: bytes, new: bytes):
    def patch(data: bytes) -> bytes:
        assert old in data
        return data.replace(old, new, 1)

    return patch


def test_only_cache_values_are_exempt(pair):
    orig, mine = pair
    # 合计、总计、大写的缓存值不同 → 豁免
    for old, new in [
        (b"SUM(E25:I25)</f><v>725</v>", b"SUM(E25:I25)</f><v>1</v>"),
        (b"SUM(D4:D24)</f><v>725</v>", b"SUM(D4:D24)</f><v>2</v>"),
        ("<v>总计：725.00</v>".encode(), "<v>总计：0.00</v>".encode()),
    ]:
        assert compare_xlsx(orig, rewrite(mine, SHEET, _sub(old, new))) == []
    # 普通格的值不同 → 抓到
    diffs = compare_xlsx(orig, rewrite(mine, SHEET, _sub("市场部".encode(), "销售部".encode())))
    assert any("E2" in d for d in diffs)


@pytest.mark.parametrize(
    ("old", "new", "expect"),
    [
        (b'<c r="A5" s="20"', b'<c r="I5" s="18" t="n"></c><c r="A5" s="20"', "乱序或重复"),  # I5 挪到 A 前
        (b'<c r="B5" s="15"', b'<c r="A5" s="20" t="n"></c><c r="B5" s="15"', "乱序或重复"),  # A5 重复
        (b'<c r="B5" s="15"', b'<c r="B6" s="15" t="n"></c><c r="B5" s="15"', "别的行的格"),
    ],
)
def test_structure_errors_detected(pair, old, new, expect):
    orig, mine = pair
    with pytest.raises(AssertionError, match=expect):
        compare_xlsx(orig, rewrite(mine, SHEET, _sub(old, new)))


def test_detail_formula_detected(pair):
    """明细格也比公式：新版 D5（本地那行；按录入先后，第 4 行是先录的跨月补贴行）多出 <f>1+1</f> → 报差异。"""
    orig, mine = pair
    patched = rewrite(mine, SHEET, _sub(b'<c r="D5" s="22"><v>', b'<c r="D5" s="22"><f>1+1</f><v>'))
    assert any("明细行不同" in d for d in compare_xlsx(orig, patched))


@pytest.mark.parametrize("make", [scenarios.exactly_21_rows, scenarios.rows_22, scenarios.subsidy_row_at_row_15])
def test_e15_scenarios_pass(tmp_path, make):
    """第 15 行有交通费（21 行、22 行的第一张）和第 15 行是补贴行（E15 为 `-`）都过比对。"""
    orig, mine = make_pair(tmp_path, make)
    assert compare_xlsx(orig, mine) == []
    assert b'r="E15"' not in zipfile.ZipFile(io.BytesIO(orig)).read(SHEET)


def test_e15_wrong_value_detected(tmp_path):
    orig, mine = make_pair(tmp_path, scenarios.rows_22)
    patched = rewrite(mine, SHEET, lambda d: re.sub(rb'(<c r="E15" s="23"><v>)[^<]*', rb"\g<1>99999", d))
    assert patched != mine
    assert any("E15 不对" in d for d in compare_xlsx(orig, patched))


def test_e15_wrong_style_detected(tmp_path):
    orig, mine = make_pair(tmp_path, scenarios.exactly_21_rows)
    diffs = compare_xlsx(orig, rewrite(mine, SHEET, _sub(b'<c r="E15" s="23">', b'<c r="E15" s="24">')))
    assert any("E15 不对" in d for d in diffs)


def test_e15_dash_on_subsidy_row(tmp_path):
    """第 15 行是补贴行时 E15 必须是 `-`；改成数字 → 报差异。"""
    orig, mine = make_pair(tmp_path, scenarios.subsidy_row_at_row_15)
    e15 = b'<c r="E15" s="23" t="inlineStr"><is><t>-</t></is></c>'
    assert e15 in zipfile.ZipFile(io.BytesIO(mine)).read(SHEET)
    diffs = compare_xlsx(orig, rewrite(mine, SHEET, _sub(e15, b'<c r="E15" s="23"><v>5</v></c>')))
    assert any("E15 不对" in d for d in diffs)


def test_e15_missing_or_extra_detected(tmp_path):
    orig, mine = make_pair(tmp_path, scenarios.exactly_21_rows)
    dropped = rewrite(mine, SHEET, lambda d: re.sub(rb'<c r="E15" s="23"><v>[^<]*</v></c>', b"", d))
    assert any("缺 E15" in d for d in compare_xlsx(orig, dropped))
    orig, mine = make_pair(tmp_path / "b", scenarios.same_day_trip)
    extra = rewrite(mine, SHEET, _sub(b'<c r="F15" s="23"', b'<c r="E15" s="23" t="n"></c><c r="F15" s="23"'))
    assert any("没内容却有 E15" in d for d in compare_xlsx(orig, extra))


def test_row_matched_to_original_row_15_compares_transport(tmp_path):
    """原版第 15 行（缺 E 格）的内容在新版挪到第 16 行：它的交通费照样要比，不能被通配放过。"""
    orig, mine = make_pair(tmp_path, scenarios.subsidy_row_at_row_15)
    patched = rewrite(mine, SHEET, lambda d: re.sub(rb'(<c r="E16" s="32"><v>)[^<]*', rb"\g<1>12345", d))
    assert patched != mine
    assert any("明细行不同" in d for d in compare_xlsx(orig, patched))
