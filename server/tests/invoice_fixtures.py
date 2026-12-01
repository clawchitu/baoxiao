"""合成的电子发票（虚构数据，仓库公开，不放真实名称、税号、发票号码）。

PDF：手写的最小 PDF。文字用不嵌字形的 Type0 字体 + ToUnicode（pdftotext 只看 ToUnicode，不需要字形），
排版仿照全电发票；第 1 页放一张二维码图（segno 生成，8 位灰度，FlateDecode）。
OFD：ZIP 包，OFD.xml + Doc_0/Pages/Page_0/Content.xml 的 TextCode。
`python -m tests.invoice_fixtures out.pdf` 写出一份给镜像自检用（tests/fixtures/invoice_synthetic.pdf）。
"""

from __future__ import annotations

import io
import sys
import zipfile
import zlib

import segno

NO = "12345678901234567890"
QR_OK = f"01,32,,{NO},285.15,20261123,,ABCD"


def _lines(no: str, date: str, item: str, subtotal: str, tax: str, total: str) -> list[tuple[int, int, str]]:
    return [
        (180, 800, "电子发票（普通发票）"),
        (320, 800, f"发票号码：{no}"),
        (320, 785, f"开票日期：{date}"),
        (40, 740, "购 名称：测试购买方有限公司"),
        (300, 740, "销 名称：测试销售方有限公司"),
        (40, 690, "项目名称"),
        (300, 690, "金 额"),
        (400, 690, "税率/征收率"),
        (480, 690, "税 额"),
        (40, 675, item),
        (300, 675, subtotal),
        (400, 675, "6%"),
        (480, 675, tax),
        (60, 640, "合 计"),
        (300, 640, f"¥{subtotal}"),
        (480, 640, f"¥{tax}"),
        (60, 625, "价税合计（大写）"),
        (180, 625, "贰佰捌拾伍圆壹角伍分"),
        (400, 625, f"（小写）¥{total}"),
        (60, 580, "开票人：测试"),
    ]


def _qr_image(text: str) -> tuple[bytes, int]:
    m = segno.make(text, error="m", micro=False).matrix
    scale, quiet = 4, 4
    n = (len(m) + 2 * quiet) * scale
    rows = []
    for y in range(n):
        my = y // scale - quiet
        row = bytearray(b"\xff" * n)
        if 0 <= my < len(m):
            for x in range(n):
                mx = x // scale - quiet
                if 0 <= mx < len(m) and m[my][mx]:
                    row[x] = 0
        rows.append(bytes(row))
    return b"".join(rows), n


def make_pdf(
    *,
    no: str = NO,
    date: str = "2026年11月23日",
    item: str = "*生产生活服务*住宿费",
    subtotal: str = "269.01",
    tax: str = "16.14",
    total: str = "285.15",
    qr: str | None = QR_OK,
) -> bytes:
    lines = _lines(no, date, item, subtotal, tax, total)
    chars = sorted({c for _, _, t in lines for c in t})
    cid = {c: i + 1 for i, c in enumerate(chars)}
    content = []
    for x, y, t in lines:
        hexs = "".join(f"{cid[c]:04X}" for c in t)
        content.append(f"BT /F1 10 Tf {x} {y} Td <{hexs}> Tj ET")
    objs: dict[int, bytes] = {}
    if qr is not None:
        img, n = _qr_image(qr)
        content.append("q 80 0 0 80 40 520 cm /Q1 Do Q")
        data = zlib.compress(img)
        objs[8] = (
            f"<< /Type /XObject /Subtype /Image /Width {n} /Height {n} /ColorSpace /DeviceGray "
            f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>\nstream\n".encode()
            + data
            + b"\nendstream"
        )
    stream = "\n".join(content).encode()
    bf = "\n".join(f"<{cid[c]:04X}> <{ord(c):04X}>" for c in chars)
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        f"{len(chars)} beginbfchar\n{bf}\nendbfchar\n"
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    ).encode()
    xobj = "/XObject << /Q1 8 0 R >>" if qr is not None else ""
    objs.update(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 5 0 R >> {xobj} >> /Contents 4 0 R >>"
            ).encode(),
            4: f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
            5: b"<< /Type /Font /Subtype /Type0 /BaseFont /TestSong /Encoding /Identity-H "
            b"/DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
            6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TestSong "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            b"/FontDescriptor 9 0 R /DW 600 >>",
            7: f"<< /Length {len(cmap)} >>\nstream\n".encode() + cmap + b"\nendstream",
            9: b"<< /Type /FontDescriptor /FontName /TestSong /Flags 4 /FontBBox [0 -200 1000 900] "
            b"/ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >>",
        }
    )
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for k in sorted(objs):
        offsets[k] = out.tell()
        out.write(f"{k} 0 obj\n".encode() + objs[k] + b"\nendobj\n")
    size = max(objs) + 1
    xref = out.tell()
    out.write(f"xref\n0 {size}\n0000000000 65535 f \n".encode())
    for k in range(1, size):
        out.write(f"{offsets[k]:010d} 00000 n \n".encode() if k in offsets else b"0000000000 65535 f \n")
    out.write(f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_ofd(
    *, no: str = NO, date: str = "2026年11月23日", item: str = "*餐饮服务*餐饮服务", total: str = "128.00"
) -> bytes:
    texts = ["电子发票（普通发票）", "发票号码：", no, "开票日期：", date, item, "价税合计（小写）", f"¥{total}"]
    body = "".join(
        f'<ofd:TextObject ID="{i + 10}" Boundary="0 0 50 5"><ofd:TextCode X="0" Y="4">{t}</ofd:TextCode>'
        "</ofd:TextObject>"
        for i, t in enumerate(texts)
    )
    page = (
        '<?xml version="1.0" encoding="UTF-8"?><ofd:Page xmlns:ofd="http://www.ofdspec.org/2016">'
        f'<ofd:Content><ofd:Layer ID="2">{body}</ofd:Layer></ofd:Content></ofd:Page>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "OFD.xml", '<?xml version="1.0" encoding="UTF-8"?><ofd:OFD xmlns:ofd="http://www.ofdspec.org/2016"/>'
        )
        zf.writestr("Doc_0/Document.xml", '<ofd:Document xmlns:ofd="http://www.ofdspec.org/2016"/>')
        zf.writestr("Doc_0/Pages/Page_0/Content.xml", page)
    return buf.getvalue()


if __name__ == "__main__":
    with open(sys.argv[1], "wb") as f:
        f.write(make_pdf())
