"""黄金样本比对（plan.md 3.3）。返回差异列表，空列表 = 一致。

1. 除 xl/worksheets/sheet1.xml 外的每个部件逐字节相同。
2. sheet1.xml：sheetData 之外的部分逐字节相同；每一行的属性相同；每个单元格的「位置、样式号、类型、公式、值」相同，
   数字按数值比（原版 450.0 == 新版 450）。
豁免（写死在这里，不许加）：
- D25–J25、A28、C28 的缓存值和类型（plan.md L1 / D10：新版写了缓存值，原版是空的）；公式和样式照比。
- 第 4–24 行的行序：非「跨月行程补贴」的行按顺序逐行比；「跨月行程补贴」行按内容配对（原版把它们追加在最后，
  新版按返回日排，L6-4）。样式号仍按位置比。
- E15：模板缺这个格，原版写不进去（静默丢掉交通费），新版补上（刻意差异，单独测试）。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, InvalidOperation

SHEET = "xl/worksheets/sheet1.xml"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CACHE_EXEMPT = {"D25", "E25", "F25", "G25", "H25", "I25", "J25", "A28", "C28"}
E15 = "E15"
DETAIL_ROWS = range(4, 25)
DETAIL_COLS = "ABCDEFGHI"
CROSS = "跨月行程补贴"
WILDCARD = object()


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


def _detail_row(cells: dict, r: int) -> tuple | None:
    vals = []
    for col in DETAIL_COLS:
        ref = f"{col}{r}"
        if ref == E15:
            vals.append(WILDCARD)
            continue
        _s, t, _f, v = cells.get(ref, (None, "n", None, ""))
        vals.append((t, v))
    if all(x is WILDCARD or x == ("n", "") for x in vals):
        return None
    return tuple(vals)


def _same_row(a: tuple, b: tuple) -> bool:
    return all(x is WILDCARD or y is WILDCARD or x == y for x, y in zip(a, b, strict=True))


def _is_cross(row: tuple) -> bool:
    return row[2] == ("inlineStr", CROSS)


def compare_xlsx(orig: bytes, new: bytes) -> list[str]:
    diffs: list[str] = []
    zo, zn = zipfile.ZipFile(io.BytesIO(orig)), zipfile.ZipFile(io.BytesIO(new))
    if sorted(zo.namelist()) != sorted(zn.namelist()):
        return [f"部件不同：{sorted(zo.namelist())} vs {sorted(zn.namelist())}"]
    for name in zo.namelist():
        if name != SHEET and zo.read(name) != zn.read(name):
            diffs.append(f"部件 {name} 字节不同")
    xo, xn = zo.read(SHEET), zn.read(SHEET)
    if _outside_sheet_data(xo) != _outside_sheet_data(xn):
        diffs.append("sheet1.xml 里 sheetData 之外的部分不同")
    rows_o, cells_o = parse_cells(xo)
    rows_n, cells_n = parse_cells(xn)
    if rows_o != rows_n:
        diffs.append(f"行属性不同：{rows_o} vs {rows_n}")

    detail_refs = {f"{c}{r}" for r in DETAIL_ROWS for c in DETAIL_COLS}
    for ref in sorted(set(cells_o) | set(cells_n)):
        if ref == E15:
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
    if len(plain_o) != len(plain_n) or not all(_same_row(a, b) for a, b in zip(plain_o, plain_n, strict=True)):
        diffs.append(f"明细行不同：\n原版 {plain_o}\n新版 {plain_n}")
    rest = [x for x in dn if _is_cross(x)]
    for a in (x for x in do if _is_cross(x)):
        hit = next((i for i, b in enumerate(rest) if _same_row(a, b)), None)
        if hit is None:
            diffs.append(f"原版的跨月补贴行在新版里找不到：{a}")
        else:
            rest.pop(hit)
    if rest:
        diffs.append(f"新版多出跨月补贴行：{rest}")
    return diffs
