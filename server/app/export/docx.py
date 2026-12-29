"""车补单 docx：往占位符模板里填空（design.md 5.3；plan.md L6-2、L6-3、L6-14、Q6）。

模板 `templates/车补报销单模板.docx` 由 `server/scripts/make_car_template.py` 从虚构样例整理出来：每个要填的位置
是单独一段（`<w:r>`），里面只有一个 `<w:t>{{占位符}}</w:t>`。这里只改 `word/document.xml`，只把占位符那个
`<w:t>` 换成文字（XML 转义、去非法控制字符、有首尾空格的加 `xml:space="preserve"`），段落和字体属性不动；
其他部件逐字节照抄。

明细行（13 行，每行 `{{time}}` `{{place}}` `{{km}}` `{{work}}` `{{note}}`）按传入顺序填；不足 13 行的空行占位符
清成空串；超过 13 行时复制最后一个明细行的 `<w:tr>` 往下加，格式不变（复制出来的行去掉 `w14:paraId`，
免得和原行重复）。

字号比样例大一档（PR-X，在模板里调好的）。姓名、部门、职务三格窄，内容在 16 号下一行放不下时用回 14 号。

和样例的刻意差异（plan.md L6-2）：「其他说明」开头写「往返」或「单程」，样例里那一格是空的；地点只写
「起点-终点」，不带「往返」字样。
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from decimal import Decimal

from app.rules.car import car_amount, car_km_total
from app.rules.models import CarHeader, CarTrip

from .ooxml import rewrite_part, xml_text
from .rmb import upper_car_form
from .xlsx import num_text, text_width

DOCUMENT_PART = "word/document.xml"
DETAIL_ROWS = 13
DETAIL_FIELDS = ("time", "place", "km", "work", "note")
SINGLE_FIELDS = (
    "fill_y",
    "fill_m",
    "fill_d",
    "name",
    "dept",
    "title",
    "phone",
    "km_total",
    "rate",
    "amount_upper",
    "amount",
    "sign_name",
    "sign_date",
)

_TR = re.compile(r"<w:tr\b[\s\S]*?</w:tr>")
_PARA_ID = re.compile(r' w14:paraId="[0-9A-Fa-f]+"')


def plain_number(v: Decimal) -> str:
    """去掉多余的 0：279、139.5、1.5。不舍入（公里最多一位小数，标准按设置原样写）。"""
    s = format(v.normalize(), "f")
    return "0" if s in ("-0", "") else s


def time_text(start: dt.date, end: dt.date) -> str:
    """单日 `10.14`；同月 `10.14-15`；跨月（含跨年）`10.31-11.1`。"""
    if start == end:
        return f"{start.month}.{start.day}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.month}.{start.day}-{end.day}"
    return f"{start.month}.{start.day}-{end.month}.{end.day}"


def place_text(t: CarTrip) -> str:
    """`起点-终点`，不带「往返」（L6-2：往返 / 单程写到「其他说明」开头，避免地点列换行）。"""
    return f"{t.origin.strip()}-{t.destination.strip()}"


def note_text(t: CarTrip) -> str:
    """「往返」或「单程」放开头，后面有说明就用「；」接上。"""
    head = "往返" if t.round_trip else "单程"
    remark = t.remark.strip()
    return f"{head}；{remark}" if remark else head


def sign_date_text(d: dt.date) -> str:
    """签字栏日期 `2026.11.30`，月日不补零（`2026.12.3`），和时间列写法一致。"""
    return f"{d.year}.{d.month}.{d.day}"


_PLACEHOLDER = re.compile(r"<w:t>\{\{(\w+)\}\}</w:t>")


def _text_elem(value: str) -> str:
    text = xml_text(value)
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return f"<w:t{space}>{text}</w:t>"


def _fill(xml: str, values: dict[str, str]) -> str:
    """一遍替换模板里的占位符，填进去的文字不会再被当成占位符扫一遍。`values` 里没有的占位符报错。"""

    def sub(m: re.Match) -> str:
        if m.group(1) not in values:
            raise ValueError(f"模板里有不认识的占位符 {{{{{m.group(1)}}}}}")
        return _text_elem(values[m.group(1)])

    return _PLACEHOLDER.sub(sub, xml)


# 表头里会放不下的三格：格子里能写字的宽度（磅，格宽减左右边距）
HEADER_CELLS = {"name": 70, "title": 70, "dept": 76}
HEADER_SIZE, HEADER_SMALL = 16, 14


def _fit_header(xml: str, values: dict[str, str]) -> str:
    """16 号一行放不下的，这一格用回原来的 14 号。"""
    for field, room in HEADER_CELLS.items():
        if text_width(values[field]) * HEADER_SIZE / 2 <= room:
            continue
        run = re.compile(r"<w:r>(?:(?!</w:r>)[\s\S])*?<w:t>\{\{" + field + r"\}\}</w:t></w:r>")
        old, new = f'w:val="{HEADER_SIZE * 2}"', f'w:val="{HEADER_SMALL * 2}"'
        xml = run.sub(lambda m, old=old, new=new: m.group(0).replace(old, new), xml)
    return xml


def _count(xml: str, field: str) -> int:
    return xml.count("<w:t>{{" + field + "}}</w:t>")


def _detail_values(t: CarTrip | None) -> dict[str, str]:
    if t is None:
        return dict.fromkeys(DETAIL_FIELDS, "")
    return {
        "time": time_text(t.start_date, t.end_date),
        "place": place_text(t),
        "km": plain_number(t.km),
        "work": t.work_content.strip(),
        "note": note_text(t),
    }


def fill_document_xml(xml: str, header: CarHeader, car_rows: Sequence[CarTrip], rate: Decimal, today: dt.date) -> str:
    for f in SINGLE_FIELDS:
        if _count(xml, f) != 1:
            raise ValueError(f"模板里占位符 {{{{{f}}}}} 应出现 1 次，实际 {_count(xml, f)} 次")
    rows = list(_TR.finditer(xml))
    detail = [m for m in rows if "<w:t>{{time}}</w:t>" in m.group(0)]
    if len(detail) != DETAIL_ROWS:
        raise ValueError(f"模板里明细行应有 {DETAIL_ROWS} 行，实际 {len(detail)} 行")
    if [rows.index(m) for m in detail] != list(range(rows.index(detail[0]), rows.index(detail[0]) + DETAIL_ROWS)):
        raise ValueError("模板里明细行不连续")
    for m in detail:
        for f in DETAIL_FIELDS:
            if _count(m.group(0), f) != 1:
                raise ValueError(f"模板明细行里占位符 {{{{{f}}}}} 应出现 1 次")

    templates = [m.group(0) for m in detail]
    clone = _PARA_ID.sub("", templates[-1])
    n = max(DETAIL_ROWS, len(car_rows))
    out_rows = []
    for i in range(n):
        tr = templates[i] if i < DETAIL_ROWS else clone
        out_rows.append(_fill(tr, _detail_values(car_rows[i] if i < len(car_rows) else None)))
    before, after = xml[: detail[0].start()], xml[detail[-1].end() :]

    km_total = car_km_total(car_rows)
    amount = car_amount(km_total, rate)
    values = {
        "fill_y": str(today.year),
        "fill_m": str(today.month),
        "fill_d": str(today.day),
        "name": header.name.strip(),
        "dept": header.dept.strip(),
        "title": header.title.strip(),
        "phone": header.phone.strip(),
        "km_total": plain_number(km_total),
        "rate": plain_number(rate),
        "amount_upper": upper_car_form(amount),
        "amount": num_text(amount),
        "sign_name": header.name.strip(),
        "sign_date": sign_date_text(today),
    }
    return _fill(_fit_header(before, values), values) + "".join(out_rows) + _fill(after, values)


def fill_car_docx(
    template_bytes: bytes, header: CarHeader, car_rows: Sequence[CarTrip], rate: Decimal, today: dt.date
) -> bytes:
    """填一张车补单。

    - `header`：姓名、所属部门、职务、联系电话。缺职务或电话不在这里拦（L6-12 由 PR10 的结算接口拦），照填空串。
      签字栏的报销人填 `header.name`（Q6），财务部、总经理两栏留空。
    - `car_rows`：这个月的车补记录，按传入顺序填（排序由调用方定）。空列表也能生成（全空、合计 0）。
    - `rate`：车补标准（元/公里，Decimal），取生成时的设置（L6-13）。
    - `today`：生成当天，调用方按 Asia/Shanghai 给（`app.clock`），用于填表日期和签字日期。
    金额 = 公里总计 × 标准，对总数四舍五入到分（L6-14），全程 Decimal。
    """
    if not isinstance(rate, Decimal):
        raise TypeError("车补标准必须是 Decimal")
    return rewrite_part(
        template_bytes, DOCUMENT_PART, lambda xml: fill_document_xml(xml, header, car_rows, rate, today)
    )
