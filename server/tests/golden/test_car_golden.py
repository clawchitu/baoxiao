"""车补单黄金样本（plan.md 3.3、PR4 验收）：用样例里的数据填模板，逐格比文字（忽略空格），和样例一致；
除 document.xml 外的部件和模板逐字节相同。模板本身由 scripts/make_car_template.py 生成，可重跑。"""

from __future__ import annotations

import io
import re
import zipfile
from decimal import Decimal

from app.export.docx import fill_car_docx
from scripts import make_car_template

from .car import (
    DOCUMENT,
    EXEMPT_CELL,
    SAMPLE,
    SAMPLE_HEADER,
    SAMPLE_RATE,
    SAMPLE_ROWS,
    SAMPLE_TODAY,
    TEMPLATE,
    compare_with_sample,
    parse_docx,
)


def golden() -> bytes:
    return fill_car_docx(TEMPLATE.read_bytes(), SAMPLE_HEADER, SAMPLE_ROWS, SAMPLE_RATE, SAMPLE_TODAY)


def parts(docx: bytes) -> list[tuple]:
    with zipfile.ZipFile(io.BytesIO(docx)) as z:
        return [
            (i.filename, i.compress_type, i.date_time, i.external_attr, i.create_system, z.read(i))
            for i in z.infolist()
        ]


def test_golden_cells_match_sample():
    out = golden()
    diffs = compare_with_sample(out, SAMPLE.read_bytes())
    assert not diffs, "\n".join(diffs)
    # 比对确实覆盖到了要填的格
    c = parse_docx(out)
    assert c[("table", 1, 3)] == "张三" and c[("table", 18, 1)] == "公里总计：137"
    assert c[("table", 19, 2)] == "大写：贰佰零伍元伍角" and c[("table", 19, 3)] == "205.5元"
    assert c[("table", 20, 2)] == "签字：张三日期：2026.11.30"
    assert c[("para", 2)] == "填表日期：2026年11月30日"


def test_only_exempt_cell_is_the_deliberate_note():
    """刻意差异（L6-2）：明细第 1 行「其他说明」新版写「往返」，样例是空的。"""
    assert EXEMPT_CELL == ("table", 5, 5)
    assert parse_docx(SAMPLE.read_bytes())[EXEMPT_CELL] == ""
    assert parse_docx(golden())[EXEMPT_CELL] == "往返"


def test_compare_catches_a_wrong_cell():
    """比对工具本身：改错一格要能查出来。"""
    bad = fill_car_docx(TEMPLATE.read_bytes(), SAMPLE_HEADER, SAMPLE_ROWS, Decimal("2"), SAMPLE_TODAY)
    diffs = compare_with_sample(bad, SAMPLE.read_bytes())
    assert any("('table', 18, 2)" in d for d in diffs)
    assert any("('table', 19, 3)" in d for d in diffs)


def test_golden_other_parts_identical_to_template():
    a, b = parts(TEMPLATE.read_bytes()), parts(golden())
    assert [p[:5] for p in a] == [p[:5] for p in b]
    for x, y in zip(a, b, strict=True):
        if x[0] != DOCUMENT:
            assert x == y, x[0]


def test_template_other_parts_identical_to_sample():
    a, b = parts(SAMPLE.read_bytes()), parts(TEMPLATE.read_bytes())
    assert [p[:5] for p in a] == [p[:5] for p in b]
    for x, y in zip(a, b, strict=True):
        if x[0] != DOCUMENT:
            assert x == y, x[0]


def test_template_is_reproducible_from_sample(tmp_path):
    """入库的模板 = 生成脚本的结果（各部件内容和属性相同）；同一台机器跑两遍逐字节相同。"""
    one, two = tmp_path / "1.docx", tmp_path / "2.docx"
    make_car_template.main(one)
    make_car_template.main(two)
    assert one.read_bytes() == two.read_bytes()
    assert parts(one.read_bytes()) == parts(TEMPLATE.read_bytes())


def test_template_shape():
    with zipfile.ZipFile(io.BytesIO(TEMPLATE.read_bytes())) as z:
        xml = z.read(DOCUMENT).decode()
    rows = re.findall(r"<w:tr\b[\s\S]*?</w:tr>", xml)
    assert len(rows) == 22
    for tr in rows[4:17]:
        assert 'w:hRule="atLeast"' in tr and 'w:hRule="exact"' not in tr
        for f in ("time", "place", "km", "work", "note"):
            assert tr.count("<w:t>{{" + f + "}}</w:t>") == 1
    ids = re.findall(r'w14:paraId="(\w+)"', xml)
    assert len(ids) == len(set(ids))
    # 样例里的数据一个都不剩
    texts = "".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", xml))
    for s in ("张三", "13800000000", "137", "205.5", "贰佰", "2026", "拜访客户", "无锡"):
        assert s not in texts, s
