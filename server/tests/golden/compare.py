"""黄金样本比对（plan.md 3.3）。返回差异列表，空列表 = 一致。

1. 除 xl/worksheets/sheet1.xml 外的每个部件逐字节相同。xl/workbook.xml 只放过唯一那张表的 name 属性：原版是模板的
   202601，新版是结算月 YYYYMM（PR-N，对齐黄总 11 月样例）；把它换回原值后必须逐字节相同。
2. sheet1.xml：sheetData 之外的部分逐字节相同；每一行的属性相同；每个单元格的「位置、样式号、类型、公式、值」相同，
   数字按数值比（原版 450.0 == 新版 450）。
豁免（写死在这里，不许加）：
- D25–J25、A28、C28 的缓存值和类型（plan.md L1 / D10：新版写了缓存值，原版是空的）；公式和样式照比。
- 第 4–24 行的行序：非「跨月行程补贴」的行按顺序逐行比；「跨月行程补贴」行按内容配对（原版把它们追加在最后，
  新版按行程的录入先后排，黄总 12/4 推翻 D1）。样式号仍按位置比。
- E15（plan.md D11）：模板缺这个格，原版写不进去（静默丢掉交通费），新版补上。只放过「原版没有这一格」：
  新版第 15 行有内容时 E15 必须存在、样式号 23、值 = D15 − F15 − G15 − H15 − I15（为 0 时是字符串 `-`）；
  第 15 行没内容时 E15 不许出现。按内容配对行时，原版第 15 行缺的 E 用它自己的 D − F − G − H − I 补出来再比，
  不用通配，同一行的其他列照常比。原版要是有 E15，就照普通格比。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, InvalidOperation

SHEET = "xl/worksheets/sheet1.xml"
WORKBOOK = "xl/workbook.xml"
_SHEET_NAME = re.compile(rb'(<sheet\b[^>]*?\bname=")([^"]*)(")')
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CACHE_EXEMPT = {"D25", "E25", "F25", "G25", "H25", "I25", "J25", "A28", "C28"}
E15 = "E15"
DETAIL_ROWS = range(4, 25)
DETAIL_COLS = "ABCDEFGHI"
E15_STYLE = "23"
CROSS = "跨月行程补贴"


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):  # type: ignore[union-attr]
        n = n * 26 + ord(ch) - 64
    return n


def parse_cells(xml: bytes) -> tuple[dict[str, dict], dict[str, tuple]]:
    """同时检查结构：行号递增、行内单元格属于本行且列号递增、没有重复的格（否则 Excel 会报修复）。"""
    root = ET.fromstring(xml)
    rows: dict[str, dict] = {}
    cells: dict[str, tuple] = {}
    last_row = 0
    for row in root.iter(NS + "row"):
        r = int(row.get("r"))
        assert r > last_row, f"行号不递增：{r}"
        last_row = r
        rows[row.get("r")] = dict(row.attrib)
        last_col = 0
        for c in row.findall(NS + "c"):
            ref = c.get("r")
            assert ref.endswith(str(r)) and ref[: -len(str(r))].isalpha(), f"第 {r} 行里有别的行的格 {ref}"
            assert _col(ref) > last_col, f"第 {r} 行的格乱序或重复：{ref}"
            last_col = _col(ref)
            t = c.get("t", "n")
            f = c.find(NS + "f")
            if t == "inlineStr":
                is_ = c.find(NS + "is")
                v = "".join(is_.itertext()) if is_ is not None else ""
            else:
                ve = c.find(NS + "v")
                v = (ve.text or "") if ve is not None else ""
            if t == "n" and v != "":
                try:
                    v = Decimal(v)
                except InvalidOperation:
                    pass
            cells[c.get("r")] = (c.get("s"), t, f.text if f is not None else None, v)
    return rows, cells


def _outside_sheet_data(xml: bytes) -> bytes:
    return re.sub(rb"<sheetData>[\s\S]*</sheetData>", b"<sheetData/>", xml)


BLANK = ("n", None, "")


def _num(cell: tuple) -> Decimal:
    """明细格的数值：数字取值，`-` 和空格算 0。"""
    return cell[2] if isinstance(cell[2], Decimal) else Decimal(0)


def _implied_e15(cells: dict) -> tuple:
    """第 15 行的交通费 = D15 − F15 − G15 − H15 − I15（小计 = 四类 + 补助）。为 0 时导出写 `-`。"""
    get = {c: cells.get(f"{c}15", (None, *BLANK)) for c in "DFGHI"}
    v = _num(get["D"][1:]) - sum((_num(get[c][1:]) for c in "FGHI"), Decimal(0))
    return ("inlineStr", None, "-") if v == 0 else ("n", None, v)


def _detail_row(cells: dict, r: int) -> tuple | None:
    vals = []
    for col in DETAIL_COLS:
        ref = f"{col}{r}"
        _s, t, f, v = cells.get(ref, (None, *BLANK))
        vals.append((t, f, v))
    if all(x == BLANK for x in vals):
        return None
    if f"E{r}" == E15 and E15 not in cells:
        vals[DETAIL_COLS.index("E")] = _implied_e15(cells)
    return tuple(vals)


def _is_cross(row: tuple) -> bool:
    return row[2] == ("inlineStr", None, CROSS)


def _check_new_e15(cells_n: dict) -> list[str]:
    row15_filled = any(cells_n.get(f"{c}15", (None, *BLANK))[1:] != BLANK for c in DETAIL_COLS if c != "E")
    e15 = cells_n.get(E15)
    if not row15_filled:
        return [] if e15 is None else [f"新版第 15 行没内容却有 E15：{e15}"]
    if e15 is None:
        return ["新版第 15 行有内容但缺 E15"]
    want = (E15_STYLE, *_implied_e15(cells_n))
    return [] if e15 == want else [f"新版 E15 不对：{e15}，应为 {want}"]


def _compare_workbook(orig: bytes, new: bytes) -> list[str]:
    """workbook.xml：新版唯一那张表的名字是 6 位 YYYYMM；换回原版的名字后逐字节相同。"""
    names_o, names_n = _SHEET_NAME.findall(orig), _SHEET_NAME.findall(new)
    if len(names_o) != 1 or len(names_n) != 1 or not re.fullmatch(rb"20[0-9]{2}(0[1-9]|1[0-2])", names_n[0][1]):
        return [f"部件 {WORKBOOK} 工作表名不对：{names_o} vs {names_n}"]
    if _SHEET_NAME.sub(lambda m: m.group(1) + names_o[0][1] + m.group(3), new) != orig:
        return [f"部件 {WORKBOOK} 字节不同"]
    return []


def compare_xlsx(orig: bytes, new: bytes) -> list[str]:
    diffs: list[str] = []
    zo, zn = zipfile.ZipFile(io.BytesIO(orig)), zipfile.ZipFile(io.BytesIO(new))
    if sorted(zo.namelist()) != sorted(zn.namelist()):
        return [f"部件不同：{sorted(zo.namelist())} vs {sorted(zn.namelist())}"]
    for name in zo.namelist():
        if name == WORKBOOK:
            diffs += _compare_workbook(zo.read(name), zn.read(name))
        elif name != SHEET and zo.read(name) != zn.read(name):
            diffs.append(f"部件 {name} 字节不同")
    xo, xn = zo.read(SHEET), zn.read(SHEET)
    if _outside_sheet_data(xo) != _outside_sheet_data(xn):
        diffs.append("sheet1.xml 里 sheetData 之外的部分不同")
    rows_o, cells_o = parse_cells(xo)
    rows_n, cells_n = parse_cells(xn)
    if rows_o != rows_n:
        diffs.append(f"行属性不同：{rows_o} vs {rows_n}")

    detail_refs = {f"{c}{r}" for r in DETAIL_ROWS for c in DETAIL_COLS}
    e15_exempt = E15 not in cells_o
    if e15_exempt:
        diffs.extend(_check_new_e15(cells_n))
    for ref in sorted(set(cells_o) | set(cells_n)):
        if ref == E15 and e15_exempt:
            continue
        a, b = cells_o.get(ref), cells_n.get(ref)
        if a is None or b is None:
            diffs.append(f"{ref} 只在一边有：原版 {a} 新版 {b}")
        elif ref in CACHE_EXEMPT:
            if (a[0], a[2]) != (b[0], b[2]):
                diffs.append(f"{ref} 样式或公式不同：原版 {a} 新版 {b}")
        elif ref in detail_refs:
            if a[0] != b[0]:
                diffs.append(f"{ref} 样式号不同：原版 {a[0]} 新版 {b[0]}")
        elif a != b:
            diffs.append(f"{ref} 不同：原版 {a} 新版 {b}")

    def detail(cells):
        out = [_detail_row(cells, r) for r in DETAIL_ROWS]
        filled = [x for x in out if x is not None]
        if out[: len(filled)] != filled:
            diffs.append("明细行中间有空行")
        return filled

    do, dn = detail(cells_o), detail(cells_n)
    if len(do) != len(dn):
        diffs.append(f"明细行数不同：原版 {len(do)} 新版 {len(dn)}")
        return diffs
    plain_o = [x for x in do if not _is_cross(x)]
    plain_n = [x for x in dn if not _is_cross(x)]
    if plain_o != plain_n:
        diffs.append(f"明细行不同：\n原版 {plain_o}\n新版 {plain_n}")
    rest = [x for x in dn if _is_cross(x)]
    for a in (x for x in do if _is_cross(x)):
        hit = next((i for i, b in enumerate(rest) if a == b), None)
        if hit is None:
            diffs.append(f"原版的跨月补贴行在新版里找不到：{a}")
        else:
            rest.pop(hit)
    if rest:
        diffs.append(f"新版多出跨月补贴行：{rest}")
    return diffs
