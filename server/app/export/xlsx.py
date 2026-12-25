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


# ---- 「摘要」列宽、行高（PR-W，黄总 12/25「摘要这一栏可不可以根据文字自动改变宽度」）----
# 宽度单位和 Excel 列宽一样：大约一个半角数字。汉字按 2 算，比实际（约 1.7–1.9）略宽，各家软件字体不同也放得下。
SUMMARY_COL = 3  # C
SUMMARY_MIN_WIDTH = 15.8796296296296  # 模板原来的宽度，不会更窄
# 上限：表已经靠「缩放到一页宽」打印，再宽字就太小了；40 约等于一行 19 个汉字
SUMMARY_MAX_WIDTH = 40
SUMMARY_PADDING = 2  # 格子左右留白
ROW_HEIGHT = 16  # 模板第 4–24 行的行高（磅）
LINE_HEIGHT = 15  # 换行后每多一行加的高度；字号最大 10 磅，宋体实际行距约 14
MAX_ROW_HEIGHT = 409  # Excel 的行高上限
MAX_COL_WIDTH = 255  # Excel 的列宽上限
# 加高的总量超过这个数，再压在一页里字就太小了：改成宽度仍缩到一页、高度可以续页
ONE_PAGE_EXTRA_HEIGHT = 280


def _char_width(ch: str) -> float:
    # 手机、Mac 上宋体的西文是不等宽的：W、@、% 和汉字差不多宽，别的大写字母和 m、w、& 也比数字宽
    if unicodedata.east_asian_width(ch) in "WFA" or ch in "W@%":
        return 2
    return 1.6 if ch.isupper() or ch in "mw&" else 1


def text_width(text: str) -> float:
    """一段文字排成一行占多宽，单位是半角字符。"""
    return sum(map(_char_width, text))


def wrapped_lines(text: str, width: float) -> int:
    """文字在 `width` 宽的格子里最多排几行。连着的字母数字当一个词，不从中间断开（一行都放不下才断）；
    每行少算一个汉字，留给「标点不放行首」这类挪字。"""
    if text_width(text) <= width - SUMMARY_PADDING:
        return 1
    room = max(width - SUMMARY_PADDING - 2, 2)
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
    longest = max(map(text_width, texts), default=0) + SUMMARY_PADDING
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


def apply_summary_fit(xml: str, texts: list[str]) -> str:
    """把 fit_summary 的结果写进工作表：<cols> 里 C 列的宽、各行的 ht，必要时允许打印续页。"""
    width, heights = fit_summary(texts)
    if width != SUMMARY_MIN_WIDTH:
        xml = _sub_once(
            rf'<col width="[^"]*"([^>]*\bmin="{SUMMARY_COL}" max="{SUMMARY_COL}"/>)',
            rf'<col width="{width:g}"\1',
            xml,
            "摘要列",
        )
    for r, h in enumerate(heights, start=FIRST_ROW):
        if h != ROW_HEIGHT:
            xml = _sub_once(rf'(<row r="{r}" ht=")[^"]*(")', rf"\g<1>{h}\2", xml, f"第 {r} 行")
    if sum(heights) - ROW_HEIGHT * len(heights) > ONE_PAGE_EXTRA_HEIGHT:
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
    if sheet.layout != "legacy":
        sx.xml = apply_summary_fit(sx.xml, [_cell_summary(line.summary, sheet.layout) for b in blocks for line in b])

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
# 模板里四边都是细线的那个边框（<borders> 第 7 个）。模板第 4–24 行有些格只有上、左边线（比如 C4、E18），
# 平时靠旁边的格补上；一个行程占几行、地区合并以后就露出缺线（黄总 12/11「第一行右边线框没有」）。
FULL_BORDER_ID = 6
GRID_COLS = "ABCDEFGHI"


def _full_border_ok(styles: str) -> bool:
    m = re.search(r"<borders\b[^>]*>([\s\S]*?)</borders>", styles)
    borders = re.findall(r"<border\b[\s\S]*?</border>", m.group(1)) if m else []
    if len(borders) <= FULL_BORDER_ID:
        return False
    b = borders[FULL_BORDER_ID]
    return all(re.search(rf'<{side} style="thin"', b) for side in ("left", "right", "top", "bottom"))


def full_border_styles(styles: str, style_ids: set[str], wrap_ids: set[str]) -> tuple[str, dict[str, str]]:
    """给 `style_ids` 里每个单元格样式各加一个「同样的字体、格式、对齐，边框换成四边细线」的副本，
    追加在 <cellXfs> 末尾。返回新的 styles.xml 和 旧样式号 → 新样式号（本来就四边细线的映射到自己）。
    `wrap_ids`（摘要格的样式）的副本同时打开自动换行：模板第 17–24 行的摘要格没开（PR-W）。"""
    if not _full_border_ok(styles):
        raise ValueError(f"报销单模板的第 {FULL_BORDER_ID + 1} 个边框不是四边细线，模板变了")
    m = re.search(r'<cellXfs count="(\d+)">([\s\S]*?)</cellXfs>', styles)
    if m is None:
        raise ValueError("报销单模板里没有 <cellXfs>")
    xfs = re.findall(r"<xf\b[^>]*?/>|<xf\b[^>]*?>[\s\S]*?</xf>", m.group(2))
    if len(xfs) != int(m.group(1)):
        raise ValueError("报销单模板的 <cellXfs> 个数对不上")
    mapping: dict[str, str] = {}
    added: list[str] = []
    for sid in sorted(style_ids, key=int):
        xf = xfs[int(sid)]
        head = re.match(r"<xf\b[^>]*?>|<xf\b[^>]*?/>", xf).group(0)  # type: ignore[union-attr]
        if re.search(rf'\bborderId="{FULL_BORDER_ID}"', head):
            mapping[sid] = sid
            continue
        new_head = re.sub(r'\bborderId="\d+"', f'borderId="{FULL_BORDER_ID}"', head)
        if "applyBorder=" in new_head:
            new_head = re.sub(r'\bapplyBorder="\d"', 'applyBorder="1"', new_head)
        else:
            new_head = new_head.replace("<xf ", '<xf applyBorder="1" ', 1)
        mapping[sid] = str(len(xfs) + len(added))
        added.append(new_head + xf[len(head) :])
    for sid in wrap_ids:
        i = int(mapping[sid]) - len(xfs)
        if i < 0 or added[i].count("<alignment ") != 1:
            raise ValueError("报销单模板的摘要格样式不是预期的样子")
        if 'wrapText="1"' not in added[i]:
            added[i] = added[i].replace("<alignment ", '<alignment wrapText="1" ')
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
    展开的排法（PR-T，merged / lines）另外改 styles.xml：明细区第 4–24 行每个格四边都有线、摘要格自动换行。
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
        new_styles, mapping = full_border_styles(styles, grid_ids, _style_ids(tpl_sheet, "C"))
        transforms[SHEET_PART] = lambda xml: restyle_grid(fill_sheet_xml(xml, sheet, header, today), mapping)
        transforms[STYLES_PART] = lambda _xml: new_styles
    return rewrite_parts(template_bytes, transforms)
