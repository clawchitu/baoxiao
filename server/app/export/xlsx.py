"""主报销单 xlsx：往模板里填空（design.md 第 6 节、plan.md L1）。

只改 `xl/worksheets/sheet1.xml`；其他部件按模板 zip 里的顺序、压缩方式、时间戳原样写回，内容逐字节相同。
单元格保留模板的样式号 `s`；文字写 `t="inlineStr"`，数字写 `<v>`；第 25 行合计、J25、A28、C28 的公式原样保留，
同时写上服务端算好的缓存值（手机预览不重算公式），`fullCalcOnLoad` 不动。

和原版的刻意差异：模板第 15 行缺 E15 这个单元格，原版 `set_cell` 找不到就静默跳过，第 12 行的交通费会丢
（D 列小计里有、E25 合计里没有）。这里按列序补上 `<c r="E15" s="23">`（和 E14 同样式）。
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from decimal import Decimal

from app.rules.models import ZERO, Header, Sheet
from app.rules.settle import ROWS_PER_SHEET, money

from .rmb import upper_xlsx_template

SHEET_PART = "xl/worksheets/sheet1.xml"
FIRST_ROW = 4
LAST_ROW = FIRST_ROW + ROWS_PER_SHEET - 1  # 24
TOTAL_ROW = 25
# 模板缺的单元格：补上时用的样式号。只有 E15 一个，别的缺了说明模板变了，直接报错。
MISSING_CELL_STYLES = {"E15": "23"}

# XML 1.0 允许的字符之外的一律去掉（保留 \t \n \r）
_ILLEGAL_XML = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def xml_text(s: str) -> str:
    s = _ILLEGAL_XML.sub("", str(s))
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def num_text(v: Decimal) -> str:
    """Decimal 规范化输出：450、418.5、0。"""
    return format(money(v).normalize(), "f")


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")


class _SheetXml:
    def __init__(self, xml: str):
        self.xml = xml

    def _find(self, ref: str) -> re.Match | None:
        return re.search(r'<c r="' + re.escape(ref) + r'"([^>]*?)(/>|>([\s\S]*?)</c>)', self.xml)

    def _style(self, ref: str) -> str:
        m = self._find(ref)
        if m is None:
            self._insert(ref)
            m = self._find(ref)
            assert m is not None
        sm = re.search(r'\bs="(\d+)"', m.group(1))
        return sm.group(1) if sm else ""

    def _insert(self, ref: str) -> None:
        if ref not in MISSING_CELL_STYLES:
            raise ValueError(f"模板里没有单元格 {ref}")
        col, row = _REF_RE.match(ref).groups()  # type: ignore[union-attr]
        rm = re.search(r'<row r="' + row + r'"[^>]*>([\s\S]*?)</row>', self.xml)
        if rm is None:
            raise ValueError(f"模板里没有第 {row} 行")
        pos = rm.end(1)
        for cm in re.finditer(r'<c r="([A-Z]+)' + row + r'"', rm.group(1)):
            if _col_index(cm.group(1)) > _col_index(col):
                pos = rm.start(1) + cm.start()
                break
        cell = f'<c r="{ref}" s="{MISSING_CELL_STYLES[ref]}" t="n"></c>'
        self.xml = self.xml[:pos] + cell + self.xml[pos:]

    def _replace(self, ref: str, cell: str) -> None:
        m = self._find(ref)
        assert m is not None
        self.xml = self.xml[: m.start()] + cell + self.xml[m.end() :]

    def _sattr(self, ref: str) -> str:
        s = self._style(ref)
        return f' s="{s}"' if s else ""

    def set_text(self, ref: str, value: str) -> None:
        sattr = self._sattr(ref)
        text = xml_text(value)
        space = ' xml:space="preserve"' if text != text.strip() else ""
        self._replace(ref, f'<c r="{ref}"{sattr} t="inlineStr"><is><t{space}>{text}</t></is></c>')

    def set_number(self, ref: str, value: Decimal) -> None:
        sattr = self._sattr(ref)
        self._replace(ref, f'<c r="{ref}"{sattr}><v>{num_text(value)}</v></c>')

    def set_amount_or_dash(self, ref: str, value: Decimal) -> None:
        if value == 0:
            self.set_text(ref, "-")
        else:
            self.set_number(ref, value)

    def set_formula_cache(self, ref: str, value: Decimal | str) -> None:
        """保留 `<f>` 原文，写上缓存值。字符串结果加 t="str"。"""
        m = self._find(ref)
        if m is None or m.group(3) is None:
            raise ValueError(f"模板里 {ref} 不是公式格")
        fm = re.search(r"<f>[\s\S]*?</f>", m.group(3))
        if fm is None:
            raise ValueError(f"模板里 {ref} 不是公式格")
        sattr = self._sattr(ref)
        if isinstance(value, Decimal):
            cell = f'<c r="{ref}"{sattr}>{fm.group(0)}<v>{num_text(value)}</v></c>'
        else:
            cell = f'<c r="{ref}"{sattr} t="str">{fm.group(0)}<v>{xml_text(value)}</v></c>'
        self._replace(ref, cell)


def totals(sheet: Sheet) -> dict[str, Decimal]:
    """第 25 行公式的结果：D–I 各列 SUM(第 4–24 行)，J25 = SUM(E25:I25)。`-` 不计入。"""
    cols = {
        "D": sum((r.subtotal for r in sheet.rows), ZERO),
        "E": sum((r.transport for r in sheet.rows), ZERO),
        "F": sum((r.lodging for r in sheet.rows), ZERO),
        "G": sum((r.entertain for r in sheet.rows), ZERO),
        "H": sum((r.office for r in sheet.rows), ZERO),
        "I": sum((r.subsidy for r in sheet.rows), ZERO),
    }
    cols = {k: money(v) for k, v in cols.items()}
    cols["J"] = money(cols["E"] + cols["F"] + cols["G"] + cols["H"] + cols["I"])
    return cols


def grand_total_text(total: Decimal) -> str:
    """A28：="总计："&TEXT(D25,"0.00")"""
    return "总计：" + format(money(total), "f")


def fill_sheet_xml(xml: str, sheet: Sheet, header: Header, today: dt.date) -> str:
    if len(sheet.rows) > ROWS_PER_SHEET:
        raise ValueError(f"一张报销单最多 {ROWS_PER_SHEET} 行，收到 {len(sheet.rows)} 行")
    sx = _SheetXml(xml)
    for i, row in enumerate(sheet.rows):
        r = FIRST_ROW + i
        sx.set_text(f"A{r}", row.region)
        sx.set_text(f"B{r}", row.date_text)
        sx.set_text(f"C{r}", row.summary)
        sx.set_number(f"D{r}", row.subtotal)
        sx.set_amount_or_dash(f"E{r}", row.transport)
        sx.set_amount_or_dash(f"F{r}", row.lodging)
        sx.set_amount_or_dash(f"G{r}", row.entertain)
        sx.set_amount_or_dash(f"H{r}", row.office)
        sx.set_amount_or_dash(f"I{r}", row.subsidy)

    sx.set_text("A2", "员工姓名：" + (header.name or ""))
    sx.set_text("C2", today.strftime("%y-%m-%d"))
    sx.set_text("E2", header.dept or "")
    sx.set_text("H2", f"{sheet.invoice_count}张")
    if header.remark:
        sx.set_text("C27", header.remark)

    t = totals(sheet)
    for col in "DEFGHIJ":
        sx.set_formula_cache(f"{col}{TOTAL_ROW}", t[col])
    sx.set_formula_cache("A28", grand_total_text(t["D"]))
    sx.set_formula_cache("C28", upper_xlsx_template(t["D"]))
    return sx.xml


def fill_xlsx(template_bytes: bytes, sheet: Sheet, header: Header, today: dt.date) -> bytes:
    """填一张报销单。`today` 由调用方按 Asia/Shanghai 给（C2 填表日期）。"""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(template_bytes)) as src, zipfile.ZipFile(out, "w") as dst:
        found = False
        for info in src.infolist():
            data = src.read(info)
            if info.filename == SHEET_PART:
                found = True
                data = fill_sheet_xml(data.decode("utf-8"), sheet, header, today).encode("utf-8")
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            zi.create_system = info.create_system
            zi.comment = info.comment
            dst.writestr(zi, data)
        if not found:
            raise ValueError("模板里没有 " + SHEET_PART)
    return out.getvalue()
