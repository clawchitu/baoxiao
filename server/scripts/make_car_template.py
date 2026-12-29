"""由车补单虚构样例整理出带占位符的空白模板（plan.md L6-2、L6-3）。可重跑，跑两遍结果逐字节相同。

    cd server && uv run python -m scripts.make_car_template

读 `reference/car/车补单_虚构样例.docx`，写 `templates/车补报销单模板.docx`。只改 `word/document.xml`：

- 每个要填的位置整理成「单独一段（`<w:r>`）里只有一个占位符」，`w:rPr` 照抄原来那段的。原来一段里前面带空格的
  （如「 137」「 贰佰零伍元伍角」）拆成「空格」一段加「占位符」一段；「车补标准：1.5元/公里」拆成三段。
- 明细行（表格第 5–17 行，13 行）：样例只有第 5 行填了字，第 6–17 行是空段落且格式不一（第 14–17 行左对齐、
  14 号字）。13 行一律照第 5 行的段落和字体（每行保留自己的 `w14:paraId`），每格一段占位符：
  `{{time}}`、`{{place}}`、`{{km}}`、`{{work}}`、`{{note}}`；行高 `w:hRule="exact"` 改成 `atLeast`，字多时换行。
- 字号往上调一档（PR-X，黄总 12/29「生成表格的字号再调大一号」，按 Word 字号下拉）：11→12、12→14、14→16，
  标题 22→24。联系电话留在 12：那一格放 11 位数字，14 号会折成两行。段落行距按同样比例收小、不对齐网格，
  上下页边距从 2.54 厘米收到 1.6 厘米，免得字大了把签字栏挤到第二页。
- 其他部件和样例逐字节相同（`docProps` 在样例里已经清过作者）。
每处替换都断言恰好命中一次；样例变了就报错，不静默生成。
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

from app.export.ooxml import rewrite_part

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "reference" / "car" / "车补单_虚构样例.docx"
TEMPLATE = ROOT / "templates" / "车补报销单模板.docx"
SAMPLE_SHA256 = "2c81c9c0528c19b768cd1caf1f194a4baefe208b5befbdcd5bd10f4704fdfa5b"
DOCUMENT = "word/document.xml"

DETAIL_FIRST, DETAIL_LAST = 5, 17  # 表格第 5–17 行（从 1 起）
DETAIL_FIELDS = ("time", "place", "km", "work", "note")

_TR = re.compile(r"<w:tr\b[\s\S]*?</w:tr>")
_PARA_ID = re.compile(r'w14:paraId="([0-9A-F]{8})"')


def _once(xml: str, old: str, new: str, where: str) -> str:
    n = xml.count(old)
    if n != 1:
        raise ValueError(f"{where}：{old!r} 应出现 1 次，实际 {n} 次")
    return xml.replace(old, new)


def _run(rpr: str, text: str) -> str:
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return f"<w:r>{rpr}<w:t{space}>{text}</w:t></w:r>"


def _split_run(xml: str, text_elem: str, parts: list[str], where: str) -> str:
    """把「只有一个 `<w:t>` 的那一段」拆成几段，每段 `w:rPr` 照抄。"""
    m = list(re.finditer(r"<w:r>(<w:rPr>(?:(?!</w:r>)[\s\S])*?</w:rPr>)" + re.escape(text_elem) + r"</w:r>", xml))
    if len(m) != 1:
        raise ValueError(f"{where}：{text_elem!r} 所在的段应出现 1 次，实际 {len(m)} 次")
    rpr = m[0].group(1)
    return xml[: m[0].start()] + "".join(_run(rpr, p) for p in parts) + xml[m[0].end() :]


def _detail_row(row5: str) -> str:
    """第 5 行 → 明细行模板：每格一段占位符，行高改 atLeast。"""
    tr = row5
    for old, field in [
        ("<w:t>11.3-4</w:t>", "time"),
        ("<w:t>无锡-苏州</w:t>", "place"),
        ("<w:t>137</w:t>", "km"),
        ('<w:t xml:space="preserve"> 拜访客户</w:t>', "work"),
    ]:
        tr = _once(tr, old, "<w:t>{{" + field + "}}</w:t>", "明细第 5 行")
    rprs = set(re.findall(r"<w:r>(<w:rPr>[\s\S]*?</w:rPr>)<w:t>", tr))
    if len(rprs) != 1:
        raise ValueError(f"明细第 5 行四段的 w:rPr 应相同，实际 {len(rprs)} 种")
    # 第 5 格（其他说明）样例是空段落：加一段，w:rPr 照抄同一行前四格
    cells = re.findall(r"<w:tc>[\s\S]*?</w:tc>", tr)
    if len(cells) != 5 or "<w:r>" in cells[4]:
        raise ValueError("明细第 5 行应有 5 格，第 5 格为空")
    last = _once(cells[4], "</w:pPr></w:p>", "</w:pPr>" + _run(rprs.pop(), "{{note}}") + "</w:p>", "明细第 5 行第 5 格")
    tr = _once(tr, cells[4], last, "明细第 5 行")
    return _once(tr, 'w:hRule="exact"', 'w:hRule="atLeast"', "明细第 5 行行高")


# 半磅为单位：11→12、12→14、14→16、22→24
NEXT_SIZE = {"22": "24", "24": "28", "28": "32", "44": "48"}


def _bigger(xml: str) -> str:
    """整张表字号往上一档，行距、首行缩进、页边距跟着收（PR-X）。"""
    phone = re.findall(r"<w:r>(?:(?!</w:r>)[\s\S])*?<w:t>\{\{phone\}\}</w:t></w:r>", xml)
    if len(phone) != 1:
        raise ValueError("找不到联系电话那一段")
    head, tail = xml.split(phone[0])

    def bump(part: str) -> str:
        return re.sub(r'(<w:sz(?:Cs)? w:val=")(\d+)(")', lambda m: m[1] + NEXT_SIZE[m[2]] + m[3], part)

    xml = bump(head) + phone[0] + bump(tail)
    # 表头几行的行距是字号的倍数：按 12/14 收小，行高和原来一样
    xml = re.sub(
        r'<w:spacing w:line="(480|360|720)" w:lineRule="auto"/>',
        lambda m: f'<w:spacing w:line="{int(m[1]) * 6 // 7}" w:lineRule="auto"/>',
        xml,
    )
    # 首行缩进按「几个字」算，字大了会缩得更多：填表日期、金额两段少缩几个字，位置和原来差不多
    xml = _once(
        xml, 'w:firstLine="4560" w:firstLineChars="1900"', 'w:firstLine="4200" w:firstLineChars="1500"', "填表日期"
    )
    xml = _once(xml, 'w:firstLine="1400" w:firstLineChars="500"', 'w:firstLine="1280" w:firstLineChars="400"', "金额")
    # 签字行：姓名后面少两个空格，名字长一点也不折行
    xml = _once(xml, ">" + " " * 12 + "日期：</w:t>", ">" + " " * 10 + "日期：</w:t>", "签字行")

    # 明细行（超过 13 行时复制的也是它）：行距固定 16 磅，两行字的行高和原来一样，不随各家软件的字体变；
    # 一行不拆到两页（PR #29 两路评审第 1 轮）
    def detail(m: re.Match) -> str:
        tr = m[0]
        if "{{time}}" not in tr:
            return tr
        tr = _once(tr, "<w:trPr>", "<w:trPr><w:cantSplit/>", "明细行")
        if tr.count("<w:pPr><w:jc ") != len(DETAIL_FIELDS):
            raise ValueError("明细行的段落格式不是预期的样子")
        return tr.replace("<w:pPr><w:jc ", '<w:pPr><w:spacing w:line="320" w:lineRule="exact"/><w:jc ')

    xml = _TR.sub(detail, xml)
    # 关掉「行对齐到网格」：网格是 15.6 磅一行，苹果宋体的 12 号字要 16.8 磅，对齐后每行占两格，行高翻倍
    xml = _once(xml, '<w:docGrid w:type="lines" w:linePitch="312"', '<w:docGrid w:linePitch="312"', "行网格")
    return _once(
        xml, 'w:top="1440" w:right="1800" w:bottom="1440"', 'w:top="900" w:right="1800" w:bottom="900"', "页边距"
    )


def make_document_xml(xml: str) -> str:
    # 段落「填表日期：____年__月__日」：年、月、日本来就各自一段
    m = re.search(r'<w:p w14:paraId="5C89E598">[\s\S]*?</w:p>', xml)
    if m is None:
        raise ValueError("找不到填表日期段落")
    p = m.group(0)
    for old, field in [("2026", "fill_y"), ("11", "fill_m"), ("30", "fill_d")]:
        p = _once(p, f"<w:t>{old}</w:t>", "<w:t>{{" + field + "}}</w:t>", "填表日期")
    xml = _once(xml, m.group(0), p, "填表日期")

    trs = _TR.findall(xml)
    if len(trs) != 22:
        raise ValueError(f"样例表格应有 22 行，实际 {len(trs)} 行")
    new = list(trs)
    r1 = _once(trs[0], "<w:t>张三</w:t>", "<w:t>{{name}}</w:t>", "第 1 行")
    new[0] = _once(r1, "<w:t>市场</w:t>", "<w:t>{{dept}}</w:t>", "第 1 行")
    r2 = _once(trs[1], "<w:t>市场</w:t>", "<w:t>{{title}}</w:t>", "第 2 行")
    new[1] = _once(r2, "<w:t>13800000000</w:t>", "<w:t>{{phone}}</w:t>", "第 2 行")

    detail = _detail_row(trs[DETAIL_FIRST - 1])
    detail_ids = _PARA_ID.findall(detail)
    for i in range(DETAIL_FIRST - 1, DETAIL_LAST):
        ids = _PARA_ID.findall(trs[i])
        if len(ids) != len(detail_ids):
            raise ValueError(f"明细第 {i + 1} 行的 paraId 个数和第 5 行不同")
        it = iter(ids)
        new[i] = _PARA_ID.sub(lambda _m, it=it: f'w14:paraId="{next(it)}"', detail)

    r18 = _split_run(trs[17], '<w:t xml:space="preserve"> 137</w:t>', [" ", "{{km_total}}"], "第 18 行")
    new[17] = _split_run(r18, "<w:t>车补标准：1.5元/公里</w:t>", ["车补标准：", "{{rate}}", "元/公里"], "第 18 行")
    r19 = _split_run(trs[18], '<w:t xml:space="preserve"> 贰佰零伍元伍角</w:t>', [" ", "{{amount_upper}}"], "第 19 行")
    new[18] = _once(r19, "<w:t>205.5</w:t>", "<w:t>{{amount}}</w:t>", "第 19 行")
    # 大写金额长了会折行，别在页尾把这一行拆到两页（PR-X）
    new[18] = _once(new[18], "<w:trPr>", "<w:trPr><w:cantSplit/>", "第 19 行")
    r20 = _once(trs[19], "<w:t>张三</w:t>", "<w:t>{{sign_name}}</w:t>", "第 20 行")
    new[19] = _once(r20, "<w:t>2026.11.30</w:t>", "<w:t>{{sign_date}}</w:t>", "第 20 行")

    pos = 0
    out = []
    for m_tr, row in zip(_TR.finditer(xml), new, strict=True):
        out.append(xml[pos : m_tr.start()])
        out.append(row)
        pos = m_tr.end()
    out.append(xml[pos:])
    result = "".join(out)

    texts = "".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", result))
    for leftover in ("张三", "13800000000", "137", "205.5", "贰佰", "2026", "拜访客户", "无锡"):
        if leftover in texts:
            raise ValueError(f"模板里还留着样例数据：{leftover!r}")
    return _bigger(result)


def build(sample_bytes: bytes) -> bytes:
    digest = hashlib.sha256(sample_bytes).hexdigest()
    if digest != SAMPLE_SHA256:
        raise ValueError(f"样例变了（sha256 {digest}），先核对 reference/car/SHA256SUMS")
    return rewrite_part(sample_bytes, DOCUMENT, make_document_xml)


def main(out: Path = TEMPLATE) -> None:
    out.write_bytes(build(SAMPLE.read_bytes()))
    print(f"写到 {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else TEMPLATE)
