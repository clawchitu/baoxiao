# /// script
# requires-python = ">=3.12"
# dependencies = ["pikepdf>=9", "fonttools>=4.50"]
# ///
"""真票脱敏（PR-M）：生成 tests/fixtures/invoice_real_*.pdf。只是开发工具，不进运行时依赖。

    uv run --script tests/fixtures/redact_real.py --drop <仓库外的清单> 原件.pdf 输出.pdf

做法（不改版式、不重排，二维码图原样保留——二维码里只有发票号码、金额、日期、校验码）：
1. 页面内容流里，文字段（Tj / TJ，按字体的 ToUnicode 解出来）等于或以清单里某一行开头的，整段清空；
   另外备注里买卖双方的地址、电话、开户行账号、订单号（下面 ALWAYS_DROP 的前缀）一律清空。
   清单写个人信息原值（旅客姓名、证件号、购买方名称和税号、电子客票号码、验证码、开票人），放在仓库外，不提交。
2. 每个字体的 ToUnicode 只留还用得着的字；字体里用不着的字形清成空字形（被清掉的字认不出、也画不出来）。
3. 删掉文档信息（/Info，里面有购买方税号）、XMP、PieceInfo、批注和签名（印章、数字签名）。
脚本最后自动自查（check()）。另外脱完用 pdftotext、strings、`qpdf --qdf --object-streams=disable`
解压后 grep 清单里的每一行（UTF-8 和 UTF-16BE 十六进制两种写法），都必须找不到；再渲染成图片人工看一遍。
"""

from __future__ import annotations

import argparse
import io
import re

import pikepdf
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._g_l_y_f import Glyph

ALWAYS_DROP = ("购买方地址", "购方开户银行", "销售方地址", "销方开户银行", "携程订单")


def _cmap(font) -> dict[int, str]:
    tu = font.get("/ToUnicode")
    out: dict[int, str] = {}
    if tu is None:
        return out
    data = tu.read_bytes().decode("latin-1")
    for block in re.findall(r"beginbfchar(.*?)endbfchar", data, re.S):
        for a, b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            out[int(a, 16)] = bytes.fromhex(b).decode("utf-16-be")
    for block in re.findall(r"beginbfrange(.*?)endbfrange", data, re.S):
        for a, b, c in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            lo, hi, start = int(a, 16), int(b, 16), int(c, 16)
            for i in range(lo, hi + 1):
                out[i] = chr(start + i - lo)
    return out


def _codes(s: pikepdf.String) -> list[int]:
    b = bytes(s)
    return [int.from_bytes(b[i : i + 2], "big") for i in range(0, len(b) - 1, 2)]


def _tounicode(pdf: pikepdf.Pdf, cmap: dict[int, str]) -> pikepdf.Stream:
    rows = "\n".join(f"<{c:04X}> <{u.encode('utf-16-be').hex().upper()}>" for c, u in sorted(cmap.items()))
    body = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        f"{len(cmap)} beginbfchar\n{rows}\nendbfchar\n"
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    )
    return pdf.make_stream(body.encode())


def _gid_map(desc) -> dict[int, int] | None:
    m = desc.get("/CIDToGIDMap")
    if m is None or (isinstance(m, pikepdf.Name) and m == "/Identity"):
        return None
    raw = m.read_bytes()
    return {i // 2: int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw) - 1, 2)}


def _widths(w) -> dict[int, object]:
    """/W 数组 → {CID: 宽度}：`c [w1 w2 …]` 或 `c1 c2 w`。"""
    out: dict[int, object] = {}
    items, i = list(w), 0
    while i < len(items):
        if isinstance(items[i + 1], pikepdf.Array):
            for j, x in enumerate(items[i + 1]):
                out[int(items[i]) + j] = x
            i += 2
        else:
            for c in range(int(items[i]), int(items[i + 1]) + 1):
                out[c] = items[i + 2]
            i += 3
    return out


def _strip_font(pdf: pikepdf.Pdf, desc, used_cids: set[int]) -> None:
    """只留用得着的字：CIDToGIDMap、/W、CIDSet 里别的 CID 去掉（CIDToGIDMap 不是 Identity 时，CID 就是原字体的
    字形号，留着能对着原字体查出被清掉的字，PR-M 自审必须修 1），字体里别的字形清成空字形。"""
    gmap = _gid_map(desc)
    keep = used_cids | {0}
    if gmap is not None:
        top = max(keep)
        raw = b"".join((gmap.get(c, 0) if c in keep else 0).to_bytes(2, "big") for c in range(top + 1))
        desc.CIDToGIDMap = pdf.make_stream(raw)
    if "/W" in desc:
        ws = _widths(desc.W)
        desc.W = pikepdf.Array([x for c in sorted(keep & ws.keys()) for x in (c, pikepdf.Array([ws[c]]))])
    fd = desc.FontDescriptor
    if "/CIDSet" in fd:
        bits = bytearray((max(keep) // 8) + 1)
        for c in keep:
            bits[c // 8] |= 0x80 >> (c % 8)
        fd.CIDSet = pdf.make_stream(bytes(bits))
    ff = fd.get("/FontFile2")
    if ff is None:
        return
    used = {0} | {gmap.get(c, 0) if gmap is not None else c for c in used_cids}
    tt = TTFont(io.BytesIO(ff.read_bytes()))
    glyf = tt["glyf"]
    for gid, name in enumerate(tt.getGlyphOrder()):
        if gid not in used:
            glyf[name] = Glyph()
    buf = io.BytesIO()
    tt.save(buf)
    ff.write(buf.getvalue())  # 写回原来那个流，Length1 跟着改
    ff.Length1 = len(buf.getvalue())


def _page_text(page) -> tuple[str, dict[str, set[int]]]:
    """页面上所有文字段连起来（不加分隔，名字拆成几段写也查得到）和每个字体用到的编码。"""
    fonts = {str(k): v for k, v in page.Resources.get("/Font", {}).items()}
    cmaps = {k: _cmap(v) for k, v in fonts.items()}
    used: dict[str, set[int]] = {k: set() for k in fonts}
    text, cur = [], None
    for operands, op in pikepdf.parse_content_stream(page):
        if str(op) == "Tf":
            cur = str(operands[0])
        if str(op) in ("Tj", "TJ", "'", '"') and cur in fonts:
            parts = list(operands[0]) if str(op) == "TJ" else [operands[-1]]
            for p in parts:
                if isinstance(p, pikepdf.String):
                    used[cur].update(_codes(p))
                    text.append("".join(cmaps[cur].get(c, "") for c in _codes(p)))
    return "".join(text), used


def check(path: str, drop: list[str]) -> None:
    """脱完自查，不过就报错（不打印原文）：只支持 Type0 / Identity-H 字体、页面上没有 Form XObject；
    清单里的字连起来也找不到；字体的 ToUnicode、CIDToGIDMap、/W 里没有用不着的 CID；没有元数据和批注。"""
    pdf = pikepdf.open(path)
    problems = []
    if "/Info" in pdf.trailer or any(k in pdf.Root for k in ("/AcroForm", "/PieceInfo", "/Metadata")):
        problems.append("还有元数据或表单")
    for n, page in enumerate(pdf.pages):
        if any(k in page.obj for k in ("/Annots", "/PieceInfo", "/Metadata")):
            problems.append(f"第 {n + 1} 页还有批注或元数据")
        for x in page.Resources.get("/XObject", {}).values():
            if x.get("/Subtype") != "/Image":
                problems.append(f"第 {n + 1} 页有非图片的 XObject，脚本不处理")
        text, used = _page_text(page)
        compact = re.sub(r"\s+", "", text)
        for i, d in enumerate(drop, 1):
            # 数字前后不能还是数字：验证码是发票号码的末 4 位，号码本身要留
            if re.search(r"(?<!\d)" + re.escape(re.sub(r"\s+", "", d)) + r"(?!\d)", compact):
                problems.append(f"第 {n + 1} 页还能读到清单第 {i} 行")
        for k, font in page.Resources.get("/Font", {}).items():
            if font.get("/Subtype") != "/Type0" or font.get("/Encoding") != "/Identity-H":
                problems.append(f"字体 {k} 不是 Type0 / Identity-H，脚本不处理")
                continue
            keep = used[str(k)] | {0}
            if set(_cmap(font)) - keep:
                problems.append(f"字体 {k} 的 ToUnicode 有用不着的字")
            for desc in font.DescendantFonts:
                gmap = _gid_map(desc) or {}
                if {c for c, g in gmap.items() if g} - keep:
                    problems.append(f"字体 {k} 的 CIDToGIDMap 有用不着的 CID")
                if "/W" in desc and set(_widths(desc.W)) - keep:
                    problems.append(f"字体 {k} 的 /W 有用不着的 CID")
    if problems:
        raise SystemExit(f"{path}: 自查没过：" + "；".join(problems))


def redact(src: str, dst: str, drop: list[str]) -> list[str]:
    pdf = pikepdf.open(src)
    dropped: list[str] = []
    for page in pdf.pages:
        fonts = {str(k): v for k, v in page.Resources.get("/Font", {}).items()}
        cmaps = {k: _cmap(v) for k, v in fonts.items()}
        used: dict[str, set[int]] = {k: set() for k in fonts}
        cur = None
        ops = []
        for operands, op in pikepdf.parse_content_stream(page):
            name = str(op)
            if name == "Tf":
                cur = str(operands[0])
            if name in ("Tj", "TJ", "'", '"') and cur in fonts:
                parts = list(operands[0]) if name == "TJ" else [operands[-1]]
                text = "".join(cmaps[cur].get(c, "") for p in parts if isinstance(p, pikepdf.String) for c in _codes(p))
                if text and any(text.startswith(d) for d in (*drop, *ALWAYS_DROP)):
                    dropped.append(text)
                    empty = pikepdf.String(b"")
                    operands = [pikepdf.Array([empty])] if name == "TJ" else [*operands[:-1], empty]
                else:
                    for p in parts:
                        if isinstance(p, pikepdf.String):
                            used[cur].update(_codes(p))
            ops.append((operands, op))
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(ops))
        for k, font in fonts.items():
            if "/ToUnicode" in font:
                font.ToUnicode = _tounicode(pdf, {c: u for c, u in cmaps[k].items() if c in used[k]})
            for desc in font.get("/DescendantFonts", []):
                _strip_font(pdf, desc, used[k])
        for key in ("/Annots", "/PieceInfo", "/Metadata"):
            if key in page.obj:
                del page.obj[key]
    for key in ("/AcroForm", "/PieceInfo", "/Metadata"):
        if key in pdf.Root:
            del pdf.Root[key]
    if "/Info" in pdf.trailer:
        del pdf.trailer["/Info"]
    pdf.save(dst, deterministic_id=True, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.disable)
    return dropped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--drop", required=True, help="要清空的文字（每行一段，开头匹配），放在仓库外")
    ap.add_argument("src")
    ap.add_argument("dst")
    a = ap.parse_args()
    with open(a.drop, encoding="utf-8") as f:
        drop = [x.strip() for x in f if x.strip()]
    n = len(redact(a.src, a.dst, drop))
    check(a.dst, drop)
    print(f"{a.dst}: 清空 {n} 段文字，自查通过")  # 不打印原文


if __name__ == "__main__":
    main()
