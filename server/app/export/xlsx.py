"""主报销单 xlsx：往模板里填空（design.md 第 6 节、plan.md L1）。

只改 `xl/worksheets/sheet1.xml`；其他部件按模板 zip 里的顺序、压缩方式、时间戳原样写回，内容逐字节相同。
单元格保留模板的样式号 `s`；文字写 `t="inlineStr"`，数字写 `<v>`；第 25 行合计、J25、A28、C28 的公式原样保留，
同时写上服务端算好的缓存值（手机预览不重算公式），`fullCalcOnLoad` 不动。

和原版的刻意差异：模板第 15 行缺 E15 这个单元格，原版 `set_cell` 找不到就静默跳过，第 12 行的交通费会丢
（D 列小计里有、E25 合计里没有）。这里按列序补上 `<c r="E15" s="23">`（和 E14 同样式）。

PR-T：出差行可能占几行（行程名 + 每条摘要一行），地区（方案 A 还有日期、金额几列）的纵向合并追加进模板已有的
`<mergeCells>`；legacy 排法不加合并，输出和改动之前逐字节一致（黄金样本）。
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from app.rules.models import ZERO, Header, Sheet
from app.rules.settle import ROWS_PER_SHEET, money, row_lines

from .ooxml import rewrite_parts, xml_text
from .rmb import upper_xlsx_template

SHEET_PART = "xl/worksheets/sheet1.xml"
WORKBOOK_PART = "xl/workbook.xml"
# 模板自带的工作表名（原版 v13 也是它）：导出时换成结算月 YYYYMM（黄总 11 月样例对比，PR-N）
TEMPLATE_SHEET_NAME = "202601"
_SHEET_TAG = re.compile(r'<sheet\b[^>]*?\bname="([^"]*)"')
FIRST_ROW = 4
LAST_ROW = FIRST_ROW + ROWS_PER_SHEET - 1  # 24
TOTAL_ROW = 25
# 「办公费」那一列的表头格（PR-O：按结算月改名）
OFFICE_HEADER = "H3"
OFFICE_DEFAULT = "办公费"
# 模板缺的单元格：补上时用的样式号。只有 E15 一个，别的缺了说明模板变了，直接报错。
MISSING_CELL_STYLES = {"E15": "23"}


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

    def add_merges(self, refs: list[str]) -> None:
        """在模板已有的 <mergeCells> 里追加合并区域（PR-T：一个行程占几行时，地区、日期等列纵向合并）。"""
        if not refs:
            return
        m = re.search(r'<mergeCells count="(\d+)">([\s\S]*?)</mergeCells>', self.xml)
        if m is None:
            raise ValueError("模板里没有 <mergeCells>")
        body = m.group(2) + "".join(f'<mergeCell ref="{r}"/>' for r in refs)
        cell = f'<mergeCells count="{int(m.group(1)) + len(refs)}">{body}</mergeCells>'
        self.xml = self.xml[: m.start()] + cell + self.xml[m.end() :]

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


AMOUNT_COLS = "EFGHI"  # 交通、住宿、招待、办公、补助；D 是小计


def fill_sheet_xml(xml: str, sheet: Sheet, header: Header, today: dt.date) -> str:
    """一行（Row）在报销单上可能占几行（PR-T，见 rules.row_lines）：第一行写地区、日期、行程名，下面每行写摘要；
    地区列按行数纵向合并。方案 A（merged）日期、金额几列也合并、只在第一行写；方案 B（lines）日期、金额每行各写各的。"""
    blocks = [row_lines(row, sheet.layout) for row in sheet.rows]
    used = sum(len(b) for b in blocks)
    if used > ROWS_PER_SHEET:
        raise ValueError(f"一张报销单最多 {ROWS_PER_SHEET} 行，收到 {used} 行")
    sx = _SheetXml(xml)
    merges: list[str] = []
    r = FIRST_ROW
    for row, lines in zip(sheet.rows, blocks, strict=True):
        sx.set_text(f"A{r}", row.region)
        for k, line in enumerate(lines):
            if line.date_text is not None:
                sx.set_text(f"B{r + k}", line.date_text)
            sx.set_text(f"C{r + k}", line.summary)
            if line.amounts is None:
                continue
            # 方案 B 行程名那行可能五列都是 0（每笔都写了摘要、没有补助）：小计也写「-」，和别的列一样。
            # 原来的一行一个行程不会出现小计为 0（每笔记账至少一项大于 0），legacy 输出不变。
            sx.set_amount_or_dash(f"D{r + k}", money(line.subtotal))  # type: ignore[arg-type]
            for col, v in zip(AMOUNT_COLS, line.amounts, strict=True):
                sx.set_amount_or_dash(f"{col}{r + k}", v)
        if len(lines) > 1:
            last = r + len(lines) - 1
            cols = "A" + ("B" if lines[1].date_text is None else "") + ("DEFGHI" if lines[1].amounts is None else "")
            merges.extend(f"{c}{r}:{c}{last}" for c in cols)
        r += len(lines)
    sx.add_merges(merges)

    sx.set_text("A2", "员工姓名：" + (header.name or ""))
    sx.set_text("C2", today.strftime("%y-%m-%d"))
    sx.set_text("E2", header.dept or "")
    sx.set_text("H2", f"{sheet.invoice_count}张")
    # 没改名时不碰这一格：和改名功能之前的输出逐字节一致
    if header.office_label and header.office_label != OFFICE_DEFAULT:
        sx.set_text(OFFICE_HEADER, header.office_label)
    if header.remark:
        sx.set_text("C27", header.remark)

    t = totals(sheet)
    for col in "DEFGHIJ":
        sx.set_formula_cache(f"{col}{TOTAL_ROW}", t[col])
    sx.set_formula_cache("A28", grand_total_text(t["D"]))
    sx.set_formula_cache("C28", upper_xlsx_template(t["D"]))
    return sx.xml


def rename_sheet_xml(xml: str, month: str) -> str:
    """xl/workbook.xml 里唯一那张工作表的名字换成结算月 YYYYMM（「2026-11」→「202611」），别的一个字节不动。
    模板里不是恰好一张表、或原名不是 202601（模板变了），直接报错。"""
    found = _SHEET_TAG.findall(xml)
    if len(found) != 1 or found[0] != TEMPLATE_SHEET_NAME or xml.count("<sheet ") != 1:
        raise ValueError(f"报销单模板的工作表不是预期的一张 {TEMPLATE_SHEET_NAME}：{found}")
    name = month.replace("-", "")
    return _SHEET_TAG.sub(lambda m: m.group(0).replace(f'name="{TEMPLATE_SHEET_NAME}"', f'name="{name}"'), xml)


def fill_xlsx(template_bytes: bytes, sheet: Sheet, header: Header, today: dt.date) -> bytes:
    """填一张报销单。`today` 由调用方按 Asia/Shanghai 给（C2 填表日期）。只改 sheet1.xml 和 workbook.xml 里的表名。"""
    return rewrite_parts(
        template_bytes,
        {
            SHEET_PART: lambda xml: fill_sheet_xml(xml, sheet, header, today),
            WORKBOOK_PART: lambda xml: rename_sheet_xml(xml, sheet.month),
        },
    )
