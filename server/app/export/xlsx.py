"""主报销单 xlsx：往模板里填空（design.md 第 6 节、plan.md L1）。

只改 `xl/worksheets/sheet1.xml`；其他部件按模板 zip 里的顺序、压缩方式、时间戳原样写回，内容逐字节相同。
单元格保留模板的样式号 `s`；文字写 `t="inlineStr"`，数字写 `<v>`；第 25 行合计、A28、C28 的公式原样保留（J25 见 PR-W），
同时写上服务端算好的缓存值（手机预览不重算公式），`fullCalcOnLoad` 不动。

和原版的刻意差异：模板第 15 行缺 E15 这个单元格，原版 `set_cell` 找不到就静默跳过，第 12 行的交通费会丢
（D 列小计里有、E25 合计里没有）。这里按列序补上 `<c r="E15" s="23">`（和 E14 同样式）。

PR-T：出差行可能占几行（行程名 + 每条摘要一行），地区（方案 A 还有日期、金额几列）的纵向合并追加进模板已有的
`<mergeCells>`；legacy 排法不加合并，输出和改动之前逐字节一致（黄金样本）。

PR-W：「摘要」列按本张表最长的摘要定宽（SUMMARY_MIN_WIDTH–SUMMARY_MAX_WIDTH），到上限还放不下的换行并加高那一行
（见 fit_summary）。摘要都放得下时列宽、行高、打印设置和模板一样；legacy 不动。
模板在表格框外的 J25 有一个核对用的 SUM(E25:I25)（和 D25 相等，没有别的公式引用它），黄总 12/25 让去掉：整格删掉，
legacy 照旧保留。

PR-X（黄总 12/29「生成表格的字号再调大一号」）：标题 14→16，表里其余的格一律宋体 12 磅（PR-AA：模板里 9、10、11 磅
混用、日期列是 Arial，各调一档后同一列还是有大有小，干脆统一）。摘要列宽、行高跟着放大；字大了以后可能放不下的
几处（地区、备注、姓名、部门、改过名的办公费表头）换行加高，金额列不够宽就加宽。
打印的四边页边距收到 0.5 英寸：打印是「缩放到一页宽」，表变大后不收页边距，字会被缩回去一截。模板的默认字体
（第 0 个样式）不动：Excel 的列宽单位是按它算的。legacy 不动。
"""

from __future__ import annotations

import datetime as dt
import io
import math
import re
import unicodedata
import zipfile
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
# 模板自带的核对格，在表格框外（见文件开头 PR-W）
CHECK_CELL = "J25"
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

    def remove(self, ref: str) -> None:
        """删掉一个格子（连同公式）。模板里没有就报错。"""
        m = self._find(ref)
        if m is None:
            raise ValueError(f"模板里没有单元格 {ref}")
        self.xml = self.xml[: m.start()] + self.xml[m.end() :]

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


# ---- 列宽、行高（PR-W 黄总 12/25「摘要这一栏可不可以根据文字自动改变宽度」；PR-X 字号调大一号）----
# 宽度单位和 Excel 列宽一样：大约一个 11 磅的半角数字。10 磅的汉字按 2 算，比实际（约 1.7–1.9）略宽，各家软件字体
# 不同也放得下；别的字号按比例放大。
SUMMARY_COL = 3  # C
TABLE_FONT = 12  # 表里除标题外统一的字号
SUMMARY_MIN_WIDTH = 15.8796296296296  # 模板原来的宽度，不会更窄
# 上限：表已经靠「缩放到一页宽」打印，再宽字就太小了；48 约等于一行 19 个汉字（和字号调大之前一样多）
SUMMARY_MAX_WIDTH = 48
SUMMARY_PADDING = 2  # 格子左右留白
TITLE_HEIGHT = 25  # 模板第 1 行的行高（磅），16 磅的标题放得下，不动
TEMPLATE_ROW_HEIGHT = 16  # 模板第 2–29 行的行高
ROW_HEIGHT = 18  # 字号调大后的行高：12 磅的字，手机、Mac 上宋体的行距是字号的 1.4 倍
LINE_HEIGHT = 17  # 换行后每多一行加的高度
MAX_ROW_HEIGHT = 409  # Excel 的行高上限
MAX_COL_WIDTH = 255  # Excel 的列宽上限
# 加高的总量超过这个数，再压在一页里字就太小了：改成宽度仍缩到一页、高度可以续页
ONE_PAGE_EXTRA_HEIGHT = 320
PAGE_MARGINS = '<pageMargins left="0.5" right="0.5" top="0.5" bottom="0.5"'
NAME_ROW = 2
HEADER_ROW = 3
REMARK_ROW = 27
REMARK_MAX_LINES = 22  # 24 行正好 409 磅，留两行给备注里太长自动换行的（备注最多 100 字）
LAST_FORM_ROW = 29  # 签字行


def _char_width(ch: str) -> float:
    # 手机、Mac 上宋体的西文是不等宽的：W、@、% 和汉字差不多宽，别的大写字母和 m、w、& 也比数字宽
    if unicodedata.east_asian_width(ch) in "WFA" or ch in "W@%":
        return 2
    return 1.6 if ch.isupper() or ch in "mw&" else 1


def text_width(text: str) -> float:
    """一段文字排成一行占多宽，单位是半角字符。"""
    return sum(map(_char_width, text))


def wrapped_lines(text: str, width: float) -> int:
    """文字（TABLE_FONT 磅）在 `width` 宽的格子里最多排几行。连着的字母数字当一个词，不从中间断开（一行都放不下才断）；
    每行少算一个汉字，留给「标点不放行首」这类挪字。"""
    room = (width - SUMMARY_PADDING) * 10 / TABLE_FONT
    if text_width(text) <= room:
        return 1
    room = max(room - 2, 2)
    n = 1
    used = 0.0
    for token in re.findall(r"[!-~]+|[^!-~]", text):
        w = text_width(token)
        if used + w <= room:
            used += w
            continue
        if used:
            n += 1
            used = 0
        for ch in token:  # 一个词就超宽的，从中间断开
            w = _char_width(ch)
            if used + w > room:
                n += 1
                used = 0
            used += w
    return n


def _cell_summary(text: str, layout: str) -> str:
    """写进格子的摘要：里面有换行的换成空格（页面上打不出换行，只有直接调接口才会有），免得白占行高。legacy 原样。"""
    return text if layout == "legacy" else " ".join(text.splitlines())


def row_height(lines: int) -> int:
    return ROW_HEIGHT + LINE_HEIGHT * (lines - 1)


def fit_summary(texts: list[str]) -> tuple[float, list[int]]:
    """(「摘要」列宽, 每行的行高)。`texts` 是第 4 行起每行的摘要。"""
    longest = max(map(text_width, texts), default=0) * TABLE_FONT / 10 + SUMMARY_PADDING
    width: float = min(max(math.ceil(longest), SUMMARY_MIN_WIDTH), SUMMARY_MAX_WIDTH)
    heights = [row_height(wrapped_lines(t, width)) for t in texts]
    # 摘要特别多、并进最后一行的（rules._fold），行高会超过 Excel 的上限，超出的字就看不见了：这时才突破列宽上限。
    # 一格约 3600 个汉字以上，Excel 自己也显示不全，不再处理
    while max(heights, default=0) > MAX_ROW_HEIGHT and width < MAX_COL_WIDTH:
        width = min(width + 5, MAX_COL_WIDTH)
        heights = [row_height(wrapped_lines(t, width)) for t in texts]
    return width, [min(h, MAX_ROW_HEIGHT) for h in heights]


def _sub_once(pattern: str, repl: str, xml: str, what: str) -> str:
    xml, n = re.subn(pattern, repl, xml)
    if n != 1:
        raise ValueError(f"报销单模板的{what}不是预期的样子（找到 {n} 处）")
    return xml


def _column_widths(xml: str) -> dict[str, float]:
    """A–I 各列的宽度。模板里 G、H 共用一个 <col>。"""
    out = {}
    for m in re.finditer(r'<col width="([^"]*)"[^>]*\bmin="(\d+)" max="(\d+)"/>', xml):
        for i in range(int(m.group(2)), min(int(m.group(3)), len(GRID_COLS)) + 1):
            out[GRID_COLS[i - 1]] = float(m.group(1))
    if len(out) != len(GRID_COLS):
        raise ValueError("报销单模板的列宽不是预期的样子")
    return out


def _set_column_width(xml: str, col: str, width: float) -> str:
    """改一列的宽度；和别的列共用一个 <col> 时先拆开。"""
    n = _col_index(col)
    for m in re.finditer(r'<col width="[^"]*"([^>]*)\bmin="(\d+)" max="(\d+)"/>', xml):
        lo, hi = int(m.group(2)), int(m.group(3))
        if lo <= n <= hi:
            old = re.match(r'<col width="([^"]*)"', m.group(0)).group(1)  # type: ignore[union-attr]
            parts = [(lo, n - 1, old), (n, n, f"{width:g}"), (n + 1, hi, old)]
            new = "".join(f'<col width="{w}"{m.group(1)}min="{a}" max="{b}"/>' for a, b, w in parts if a <= b)
            return xml[: m.start()] + new + xml[m.end() :]
    raise ValueError(f"报销单模板里没有 {col} 列")


def amount_width(value: Decimal) -> float:
    """金额不显示成 #### 至少要多宽：按两位小数的写法算位数、按字号比例放大，左右留 1.5。"""
    return len(f"{money(value):f}") * TABLE_FONT / 11 + 1.5


def remark_text(remark: str) -> str:
    """备注原样写；敲了很多个换行、行高会超过 Excel 上限的，换行改成空格，不然最后几行看不见。"""
    lines = remark.splitlines()
    return " ".join(lines) if len(lines) > REMARK_MAX_LINES else remark


def office_header_size(label: str) -> tuple[float, int]:
    """「办公费」那一列改名以后（最多 8 个字）表头要的（列宽, 行数）：模板的宽度只放得下 3 个 12 磅的汉字，4 个字的
    加宽到一行放得下；再长的排两行，每行放 5 个字，留一个字给括号这类不能放在行首、行尾的标点。"""
    units = text_width(label)
    if units <= 6:
        return 0, 1
    if units <= 8:
        return 10.5, 1
    return 12.7, math.ceil(units / 8)


def apply_layout(
    xml: str,
    name_text: str,
    dept: str,
    regions: list[tuple[str, int]],
    summaries: list[str],
    cols_total: dict[str, Decimal],
    office_label: str,
    remark: str,
) -> str:
    """按内容定列宽、行高和打印设置（非 legacy）。`regions` 是每个行程（地区名，占几行）；`summaries` 是第 4 行起
    每行的摘要；`name_text`、`dept` 是第 2 行的姓名、部门；`cols_total` 是各金额列的合计（比列里任何一个数都长，
    按它定宽）。"""
    before = _column_widths(xml)
    widths = dict(before)
    widths["C"], heights = fit_summary(summaries)
    for col in "D" + AMOUNT_COLS:
        widths[col] = max(widths[col], round(amount_width(cols_total[col]), 1))
    office_width, office_lines = office_header_size(office_label)
    widths["H"] = max(widths["H"], office_width)
    for col, w in widths.items():
        if w != before[col]:
            xml = _set_column_width(xml, col, w)

    rows = dict.fromkeys(range(2, LAST_FORM_ROW + 1), ROW_HEIGHT)
    rows.update(enumerate(heights, start=FIRST_ROW))
    r = FIRST_ROW
    for region, n in regions:  # 地区名太长时换行：这个行程占的几行加起来不够高，补在第一行
        need = row_height(wrapped_lines(region, widths["A"]))
        rows[r] += max(0, need - sum(rows[r + k] for k in range(n)))
        r += n
    rows[NAME_ROW] = row_height(max(wrapped_lines(name_text, widths["A"]), wrapped_lines(dept, widths["E"])))
    rows[HEADER_ROW] = row_height(office_lines)
    room = sum(widths[c] for c in "CDEFGHI")
    rows[REMARK_ROW] = row_height(sum(wrapped_lines(t, room) for t in remark_text(remark).splitlines()) or 1)
    for r, h in rows.items():
        xml = _sub_once(
            rf'(<row r="{r}" ht="){TEMPLATE_ROW_HEIGHT}(")', rf"\g<1>{min(h, MAX_ROW_HEIGHT)}\2", xml, f"第 {r} 行"
        )

    xml = _sub_once(r'<pageMargins left="0.75" right="0.75" top="1" bottom="1"', PAGE_MARGINS, xml, "页边距")
    if sum(rows.values()) - ROW_HEIGHT * len(rows) > ONE_PAGE_EXTRA_HEIGHT:
        # 模板是 fitToPage，宽、高默认都是 1 页；高设成 0 = 不限页数，宽仍是一页
        xml = _sub_once(r"<pageSetup ", '<pageSetup fitToHeight="0" ', xml, "打印设置")
    return xml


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
            sx.set_text(f"C{r + k}", _cell_summary(line.summary, sheet.layout))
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
    t = totals(sheet)
    name_text, dept = "员工姓名：" + (header.name or ""), header.dept or ""
    if sheet.layout != "legacy":  # 姓名、部门里敲的换行换成空格，行高才算得准
        name_text, dept = " ".join(name_text.splitlines()), " ".join(dept.splitlines())
    if sheet.layout != "legacy":
        sx.xml = apply_layout(
            sx.xml,
            name_text,
            dept,
            [(row.region, len(b)) for row, b in zip(sheet.rows, blocks, strict=True)],
            [_cell_summary(line.summary, sheet.layout) for b in blocks for line in b],
            t,
            header.office_label or OFFICE_DEFAULT,
            header.remark,
        )

    sx.set_text("A2", name_text)
    sx.set_text("C2", today.strftime("%y-%m-%d"))
    sx.set_text("E2", dept)
    sx.set_text("H2", f"{sheet.invoice_count}张")
    # 没改名时不碰这一格：和改名功能之前的输出逐字节一致
    if header.office_label and header.office_label != OFFICE_DEFAULT:
        sx.set_text(OFFICE_HEADER, header.office_label)
    if header.remark:
        sx.set_text("C27", header.remark if sheet.layout == "legacy" else remark_text(header.remark))

    if sheet.layout != "legacy":
        sx.remove(CHECK_CELL)
    for col in "DEFGHIJ" if sheet.layout == "legacy" else "DEFGHI":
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


STYLES_PART = "xl/styles.xml"
# 「再调大一号」（PR-X）：标题按 Excel 字号下拉往上一档，其余统一成 TABLE_FONT
NEXT_FONT_SIZE = {"9": str(TABLE_FONT), "10": str(TABLE_FONT), "11": str(TABLE_FONT), "14": "16"}
TABLE_FONT_NAME = "宋体"
# 模板里四边都是细线的那个边框（<borders> 第 7 个）。模板第 4–24 行有些格只有上、左边线（比如 C4、E18），
# 平时靠旁边的格补上；一个行程占几行、地区合并以后就露出缺线（黄总 12/11「第一行右边线框没有」）。
FULL_BORDER_ID = 6
GRID_COLS = "ABCDEFGHI"
# 要打开自动换行的格（模板没开）：备注；第 2 行姓名、部门那几格（共用一个样式，别处没用到它）
WRAP_CELLS = ("C27", "E2")


def _cell_xfs(styles: str) -> tuple[re.Match, list[str]]:
    m = re.search(r'<cellXfs count="(\d+)">([\s\S]*?)</cellXfs>', styles)
    if m is None:
        raise ValueError("报销单模板里没有 <cellXfs>")
    xfs = re.findall(r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>", m.group(2))
    if len(xfs) != int(m.group(1)):
        raise ValueError("报销单模板的 <cellXfs> 个数对不上")
    return m, xfs


def bigger_fonts(styles: str) -> str:
    """标题 16 磅，别的单元格样式都是宋体 12 磅（颜色、粗细照旧，PR-X、PR-AA）：字体各加一个改好的副本追加在 <fonts>
    末尾，样式改指副本，样式号不变。
    第 0 个样式和它的字体不动——那是工作簿的默认字体，Excel 按它换算列宽。"""
    m = re.search(r'<fonts count="(\d+)"([^>]*)>([\s\S]*?)</fonts>', styles)
    fonts = re.findall(r"<font>[\s\S]*?</font>", m.group(3)) if m else []
    if m is None or len(fonts) != int(m.group(1)):
        raise ValueError("报销单模板的 <fonts> 不是预期的样子")
    cm, xfs = _cell_xfs(styles)
    new_ids: dict[str, str] = {}
    added: list[str] = []

    def bigger(fm: re.Match) -> str:
        fid = fm.group(1)
        if fid not in new_ids:
            font = fonts[int(fid)]
            size = re.search(r'<sz val="([^"]+)"/>', font)
            if size is None or size.group(1) not in NEXT_FONT_SIZE:
                raise ValueError(f"报销单模板第 {fid} 个字体的字号不是预期的样子")
            new_ids[fid] = str(len(fonts) + len(added))
            font = font.replace(size.group(0), f'<sz val="{NEXT_FONT_SIZE[size.group(1)]}"/>')
            # <scheme> 是「跟着主题字体走」，Excel 里比 <name> 优先（数字、西文会变成 Calibri），一起去掉
            font = re.sub(r"<scheme [^>]*/>", "", font)
            added.append(re.sub(r'<name val="[^"]*"/>', f'<name val="{TABLE_FONT_NAME}"/>', font))
        return f'fontId="{new_ids[fid]}"'

    body = xfs[0] + "".join(re.sub(r'\bfontId="(\d+)"', bigger, xf) for xf in xfs[1:])
    styles = styles[: cm.start(2)] + body + styles[cm.end(2) :]
    if m.start() > cm.start():
        raise ValueError("报销单模板的 <fonts> 不在 <cellXfs> 前面")
    block = f'<fonts count="{len(fonts) + len(added)}"{m.group(2)}>{m.group(3)}{"".join(added)}</fonts>'
    return styles[: m.start()] + block + styles[m.end() :]


def _full_border_ok(styles: str) -> bool:
    m = re.search(r"<borders\b[^>]*>([\s\S]*?)</borders>", styles)
    borders = re.findall(r"<border\b[\s\S]*?</border>", m.group(1)) if m else []
    if len(borders) <= FULL_BORDER_ID:
        return False
    b = borders[FULL_BORDER_ID]
    return all(re.search(rf'<{side} style="thin"', b) for side in ("left", "right", "top", "bottom"))


def _with_full_border(xf: str) -> str:
    head = re.match(r"<xf\b[^>]*?>|<xf\b[^>]*?/>", xf).group(0)  # type: ignore[union-attr]
    if re.search(rf'\bborderId="{FULL_BORDER_ID}"', head):
        return xf
    new_head = re.sub(r'\bborderId="\d+"', f'borderId="{FULL_BORDER_ID}"', head)
    if "applyBorder=" in new_head:
        new_head = re.sub(r'\bapplyBorder="\d"', 'applyBorder="1"', new_head)
    else:
        new_head = new_head.replace("<xf ", '<xf applyBorder="1" ', 1)
    return new_head + xf[len(head) :]


def _with_wrap(xf: str) -> str:
    if xf.count("<alignment ") != 1:
        raise ValueError("报销单模板里要换行的格，样式不是预期的样子")
    return xf if 'wrapText="1"' in xf else xf.replace("<alignment ", '<alignment wrapText="1" ')


def wrap_style(styles: str, sid: str) -> str:
    """把第 `sid` 个样式改成自动换行（只给明细区以外的格用的样式，见 WRAP_CELLS）。"""
    m, xfs = _cell_xfs(styles)
    xfs[int(sid)] = _with_wrap(xfs[int(sid)])
    return styles[: m.start(2)] + "".join(xfs) + styles[m.end(2) :]


def full_border_styles(styles: str, style_ids: set[str], wrap_ids: set[str]) -> tuple[str, dict[str, str]]:
    """给 `style_ids` 里每个单元格样式各加一个「同样的字体、格式、对齐，边框换成四边细线」的副本，
    追加在 <cellXfs> 末尾。返回新的 styles.xml 和 旧样式号 → 新样式号（本来就四边细线的映射到自己）。
    `wrap_ids`（摘要、地区格的样式）的副本同时打开自动换行：模板有的行没开（PR-W、PR-X）。"""
    if not _full_border_ok(styles):
        raise ValueError(f"报销单模板的第 {FULL_BORDER_ID + 1} 个边框不是四边细线，模板变了")
    m, xfs = _cell_xfs(styles)
    mapping: dict[str, str] = {}
    added: list[str] = []
    for sid in sorted(style_ids, key=int):
        xf = xfs[int(sid)]
        new = _with_full_border(xf)
        if sid in wrap_ids:
            new = _with_wrap(new)
        if new == xf:
            mapping[sid] = sid
            continue
        mapping[sid] = str(len(xfs) + len(added))
        added.append(new)
    if not added:
        return styles, mapping
    block = f'<cellXfs count="{len(xfs) + len(added)}">{m.group(2)}{"".join(added)}</cellXfs>'
    return styles[: m.start()] + block + styles[m.end() :], mapping


def _style_ids(sheet_xml: str, cols: str) -> set[str]:
    """第 4–24 行 `cols` 这几列用到的样式号。"""
    ids = set()
    for r in range(FIRST_ROW, LAST_ROW + 1):
        for col in cols:
            m = re.search(rf'<c r="{col}{r}"[^>]*?\bs="(\d+)"', sheet_xml)
            if m:
                ids.add(m.group(1))
    return ids


def restyle_grid(xml: str, mapping: dict[str, str]) -> str:
    """第 4–24 行 A–I 每个格换成四边细线的样式（mapping 见 full_border_styles）。模板缺的格（E15）没写过
    内容时也补上，不然那一格没有边线。"""
    sx = _SheetXml(xml)
    for r in range(FIRST_ROW, LAST_ROW + 1):
        for col in GRID_COLS:
            if sx._find(f"{col}{r}") is None:
                sx._insert(f"{col}{r}")
    xml = sx.xml
    for r in range(FIRST_ROW, LAST_ROW + 1):
        for col in GRID_COLS:
            ref = f"{col}{r}"
            xml = re.sub(
                rf'(<c r="{ref}"[^>]*?\bs=")(\d+)(")',
                lambda m: m.group(1) + mapping[m.group(2)] + m.group(3),
                xml,
                count=1,
            )
    return xml


def fill_xlsx(template_bytes: bytes, sheet: Sheet, header: Header, today: dt.date) -> bytes:
    """填一张报销单。`today` 由调用方按 Asia/Shanghai 给（C2 填表日期）。只改 sheet1.xml 和 workbook.xml 里的表名；
    展开的排法（PR-T，merged / lines）另外改 styles.xml：明细区第 4–24 行每个格四边都有线，字号放大统一，
    摘要、地区、备注、姓名、部门格自动换行。
    legacy 不动样式。"""
    transforms = {
        SHEET_PART: lambda xml: fill_sheet_xml(xml, sheet, header, today),
        WORKBOOK_PART: lambda xml: rename_sheet_xml(xml, sheet.month),
    }
    if sheet.layout != "legacy":
        with zipfile.ZipFile(io.BytesIO(template_bytes)) as z:
            tpl_sheet = z.read(SHEET_PART).decode("utf-8")
            styles = z.read(STYLES_PART).decode("utf-8")
        # 模板缺的 E15 补上时用的样式也算进去
        grid_ids = _style_ids(tpl_sheet, GRID_COLS) | set(MISSING_CELL_STYLES.values())
        styles = bigger_fonts(styles)
        for ref in WRAP_CELLS:
            styles = wrap_style(styles, _SheetXml(tpl_sheet)._style(ref))
        new_styles, mapping = full_border_styles(styles, grid_ids, _style_ids(tpl_sheet, "AC"))
        transforms[SHEET_PART] = lambda xml: restyle_grid(fill_sheet_xml(xml, sheet, header, today), mapping)
        transforms[STYLES_PART] = lambda _xml: new_styles
    return rewrite_parts(template_bytes, transforms)
