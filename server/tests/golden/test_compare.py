"""比对工具自己的测试：确认它真能抓到差异，豁免项只有那三类。"""

from __future__ import annotations

import io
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
