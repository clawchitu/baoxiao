"""车补单 docx 填空（design.md 5.3；plan.md L6-2、L6-3、L6-14、Q6）。比对以 XML 解析为准。"""

from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal as D

import pytest

from app.export.docx import fill_car_docx, note_text, place_text, plain_number, sign_date_text, time_text
from app.rules import CarHeader, CarTrip, car_amount, car_km_total
from tests.golden.car import DOCUMENT, TEMPLATE, W, parse_docx, regular_rows

TPL = TEMPLATE.read_bytes()
HEADER = CarHeader("王小明", "市场部", "销售经理", "13900000000")
TODAY = dt.date(2026, 12, 3)


def trip(start=(11, 3), end=(11, 4), o="无锡", d="上海", km="279", rt=True, work="拜访客户", remark=""):
    return CarTrip(dt.date(2026, *start), dt.date(2026, *end), o, d, D(km), rt, work, remark)


def fill(rows, header=HEADER, rate="1.5", today=TODAY) -> bytes:
    return fill_car_docx(TPL, header, rows, D(rate), today)


def cells(docx: bytes) -> dict:
    return parse_docx(docx)


def doc_xml(docx: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(docx)) as z:
        return z.read(DOCUMENT).decode()


def test_other_parts_byte_identical_same_order_and_metadata():
    out = fill([trip()])
    with zipfile.ZipFile(io.BytesIO(TPL)) as a, zipfile.ZipFile(io.BytesIO(out)) as b:
        ia, ib = a.infolist(), b.infolist()
        assert [i.filename for i in ia] == [i.filename for i in ib]
        for x, y in zip(ia, ib, strict=True):
            assert (x.compress_type, x.date_time, x.external_attr) == (y.compress_type, y.date_time, y.external_attr)
            if x.filename != DOCUMENT:
                assert a.read(x) == b.read(y), x.filename
        assert b.testzip() is None
        ET.fromstring(b.read(DOCUMENT))


def test_header_fill_date_sign_and_totals():
    rows = [trip(km="279"), trip(start=(11, 14), end=(11, 14), km="139.5", rt=False, work="送货", remark="客户在园区")]
    c = cells(fill(rows))
    assert c[("para", 2)] == "填表日期：2026年12月3日"
    assert (c[("table", 1, 3)], c[("table", 1, 5)]) == ("王小明", "市场部")
    assert (c[("table", 2, 3)], c[("table", 2, 5)]) == ("销售经理", "13900000000")
    assert [c[("table", 5, i)] for i in range(1, 6)] == ["11.3-4", "无锡-上海", "279", "拜访客户", "往返"]
    assert [c[("table", 6, i)] for i in range(1, 6)] == ["11.14", "无锡-上海", "139.5", "送货", "单程；客户在园区"]
    assert c[("table", 18, 1)] == "公里总计：418.5"
    assert c[("table", 18, 2)] == "车补标准：1.5元/公里"
    # 418.5 × 1.5 = 627.75
    assert c[("table", 19, 2)] == "大写：陆佰贰拾柒元柒角伍分"
    assert c[("table", 19, 3)] == "627.75元"
    assert c[("table", 20, 2)] == "签字：王小明日期：2026.12.3"
    assert c[("table", 21, 2)] == c[("table", 22, 2)] == "签字：日期："


def test_amount_rounds_total_not_rows_half_up():
    """L6-14：对总数四舍五入到分（ROUND_HALF_UP）。五行 0.1 公里 × 1.25：总数 0.625 → 0.63（四舍六入五成双会是 0.62）；
    逐行舍入再加会是 0.13 × 5 = 0.65。"""
    rows = [trip(km="0.1") for _ in range(5)]
    assert car_amount(car_km_total(rows), D("1.25")) == D("0.63")
    c = cells(fill(rows, rate="1.25"))
    assert c[("table", 18, 1)] == "公里总计：0.5"
    assert c[("table", 18, 2)] == "车补标准：1.25元/公里"
    assert c[("table", 19, 3)] == "0.63元"
    assert c[("table", 19, 2)] == "大写：陆角叁分"


@pytest.mark.parametrize(
    ("km", "rate", "amount", "upper"),
    [
        ("137", "1.5", "205.5", "贰佰零伍元伍角"),
        ("136", "1.5", "204", "贰佰零肆元整"),
        ("279", "1.5", "418.5", "肆佰壹拾捌元伍角"),
        ("139.5", "1.5", "209.25", "贰佰零玖元贰角伍分"),
    ],
)
def test_amount_and_upper(km, rate, amount, upper):
    c = cells(fill([trip(km=km)], rate=rate))
    assert c[("table", 19, 3)] == amount + "元"
    assert c[("table", 19, 2)] == "大写：" + upper


def test_no_rows_gives_zero():
    c = cells(fill([]))
    assert c[("table", 18, 1)] == "公里总计：0"
    assert c[("table", 19, 2)] == "大写：零元整"
    assert c[("table", 19, 3)] == "0元"
    assert all(c[("table", r, i)] == "" for r in range(5, 18) for i in range(1, 6))


def test_time_text():
    assert time_text(dt.date(2026, 10, 14), dt.date(2026, 10, 15)) == "10.14-15"
    assert time_text(dt.date(2026, 10, 31), dt.date(2026, 11, 1)) == "10.31-11.1"
    assert time_text(dt.date(2026, 10, 14), dt.date(2026, 10, 14)) == "10.14"
    assert time_text(dt.date(2026, 12, 31), dt.date(2027, 1, 2)) == "12.31-1.2"


def test_place_note_and_numbers():
    assert place_text(trip(o=" 无锡 ", d="上海 ")) == "无锡-上海"
    assert note_text(trip(rt=True)) == "往返"
    assert note_text(trip(rt=False)) == "单程"
    assert note_text(trip(rt=True, remark=" 带样品 ")) == "往返；带样品"
    assert [plain_number(D(x)) for x in ("279", "279.0", "139.5", "1.50", "100", "0", "0.0")] == [
        "279",
        "279",
        "139.5",
        "1.5",
        "100",
        "0",
        "0",
    ]
    assert sign_date_text(dt.date(2026, 11, 30)) == "2026.11.30"
    assert sign_date_text(dt.date(2026, 12, 3)) == "2026.12.3"


def test_fewer_than_13_rows_blank_rest_keep_13_rows():
    out = fill(regular_rows(3))
    c = cells(out)
    assert all(c[("table", r, 1)] for r in range(5, 8))
    assert all(c[("table", r, i)] == "" for r in range(8, 18) for i in range(1, 6))
    assert c[("table", 18, 1)].startswith("公里总计")
    assert "{{" not in doc_xml(out)


def _rows(xml: str) -> list[str]:
    return re.findall(r"<w:tr\b[\s\S]*?</w:tr>", xml)


def test_more_than_13_rows_clone_last_detail_row():
    data = regular_rows(20)
    out = fill(data)
    xml = doc_xml(out)
    rows = _rows(xml)
    assert len(rows) == 22 + 7
    c = cells(out)
    for i, t in enumerate(data):
        assert c[("table", 5 + i, 1)] == time_text(t.start_date, t.end_date)
        assert c[("table", 5 + i, 4)] == t.work_content
    assert c[("table", 25, 1)].startswith("公里总计")
    assert c[("table", 25, 1)] == "公里总计：" + plain_number(car_km_total(data))
    # 复制出来的行：格式和第 13 个明细行一样（只差 paraId 和文字），不带 paraId
    tpl_last = _rows(doc_xml(fill(data[:13])))[16]

    def shape(tr: str) -> str:
        return re.sub(r"<w:t(?: [^>]*)?>[^<]*</w:t>", "<w:t/>", re.sub(r' w14:paraId="\w+"', "", tr))

    for tr in rows[17:24]:
        assert "w14:paraId" not in tr
        assert shape(tr) == shape(tpl_last)
    ids = re.findall(r'w14:paraId="(\w+)"', xml)
    assert len(ids) == len(set(ids))
    assert "{{" not in xml


def test_detail_rows_at_least_height_and_same_format():
    xml = doc_xml(fill(regular_rows(13)))
    rows = _rows(xml)
    for tr in rows[4:17]:
        assert '<w:trHeight w:val="510" w:hRule="atLeast"/>' in tr
    assert 'w:hRule="exact"' not in "".join(rows[4:17])


def test_escape_illegal_chars_and_preserve_spaces():
    t = trip(o="A&B", d="<C>", work='"引号" 工作\x01内容\x0b', remark=" 前后有空格 ")
    out = fill([t], header=CarHeader("王&小明", "部<门>", "", ""))
    xml = doc_xml(out)
    ET.fromstring(xml)
    c = cells(out)
    assert c[("table", 5, 2)] == "A&B-<C>"
    assert c[("table", 5, 4)] == '"引号"工作内容'
    assert c[("table", 1, 3)] == "王&小明"
    assert c[("table", 20, 2)] == "签字：王&小明日期：2026.12.3"
    assert "\x01" not in xml and "\x0b" not in xml
    # 文字里间有空格：xml:space 只在首尾有空格时加；表头首尾空格去掉
    root = ET.fromstring(xml)
    texts = {(t.text or ""): t.get("{http://www.w3.org/XML/1998/namespace}space") for t in root.iter(W + "t")}
    assert texts['"引号" 工作内容'] is None


def test_preserve_attr_when_value_has_edge_spaces():
    out = fill([trip(work=" 拜访 ")])
    # 工作内容去首尾空格；地点、说明也去
    assert cells(out)[("table", 5, 4)] == "拜访"
    xml = doc_xml(out)
    assert '<w:t xml:space="preserve"> </w:t>' in xml  # 模板原有的空格段还在


def test_missing_title_phone_filled_blank():
    c = cells(fill([trip()], header=CarHeader("王小明", "市场部", "", "")))
    assert (c[("table", 2, 3)], c[("table", 2, 5)]) == ("", "")


def test_user_text_that_looks_like_placeholder_is_not_reinterpreted():
    out = fill([trip(work="{{name}}", remark="{{amount}}")], header=CarHeader("{{phone}}", "部", "职", "电话"))
    c = cells(out)
    assert c[("table", 5, 4)] == "{{name}}"
    assert c[("table", 5, 5)] == "往返；{{amount}}"
    assert c[("table", 1, 3)] == "{{phone}}"
    assert c[("table", 2, 5)] == "电话"


def test_only_placeholder_runs_change():
    """模板里每个占位符都单独一段、只有一个 <w:t>；填完后段的 w:rPr 和模板一样（格式不动）。"""
    tpl_xml = doc_xml(TPL)
    runs = re.findall(r"<w:r>((?:(?!</w:r>)[\s\S])*?\{\{\w+\}\}(?:(?!</w:r>)[\s\S])*?)</w:r>", tpl_xml)
    assert len(runs) == 13 + 13 * 5
    for r in runs:
        assert r.count("<w:t>") == 1 and re.fullmatch(r"<w:rPr>[\s\S]*?</w:rPr><w:t>\{\{\w+\}\}</w:t>", r), r
    out_xml = doc_xml(fill(regular_rows(13)))
    strip = re.compile(r"<w:t(?: [^>]*)?>[^<]*</w:t>")
    assert strip.sub("<w:t/>", out_xml) == strip.sub("<w:t/>", tpl_xml)


def test_rejects_bad_input():
    with pytest.raises(TypeError):
        fill_car_docx(TPL, HEADER, [trip()], 1.5, TODAY)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        CarTrip(TODAY, TODAY, "a", "b", 1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        CarTrip(TODAY, TODAY, "a", "b", D("1.25"))
    with pytest.raises(ValueError):
        CarTrip(TODAY, TODAY, "a", "b", D("-1"))
    with pytest.raises(ValueError):
        CarTrip(TODAY, TODAY - dt.timedelta(days=1), "a", "b", D("1"))
    with pytest.raises(ValueError):
        car_amount(D("1"), D("-1"))


def test_template_without_placeholders_is_rejected():
    from tests.golden.car import SAMPLE

    with pytest.raises(ValueError, match="占位符"):
        fill_car_docx(SAMPLE.read_bytes(), HEADER, [trip()], D("1.5"), TODAY)


def test_device_samples(tmp_path):
    """真机核对用的样例（docs/device-checklist.md PR4，CI artifact）能生成、是合法 docx。"""
    from tests.tools.device_samples import write_car_samples

    names = write_car_samples(tmp_path)
    assert names
    for n in names:
        with zipfile.ZipFile(tmp_path / n) as z:
            assert z.testzip() is None
            ET.fromstring(z.read(DOCUMENT))
