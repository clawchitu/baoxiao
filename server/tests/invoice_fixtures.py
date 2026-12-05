"""合成的电子发票（虚构数据，仓库公开，不放真实名称、税号、发票号码）。

PDF：手写的最小 PDF。文字用不嵌字形的 Type0 字体 + ToUnicode（pdftotext 只看 ToUnicode，不需要字形），
排版仿照全电发票；第 1 页放一张二维码图（segno 生成，8 位灰度，FlateDecode）。
gb1=True：照 12306 铁路电子客票的字体（PR-R）——中文字体不嵌入、没有 ToUnicode、编码 UniGB-UCS2-H（Adobe-GB1），
pdftotext 要靠 poppler-data 里的 CMap 才认得出中文；没装 poppler-data 中文全丢（「Missing language pack」）。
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


_CN = "零壹贰叁肆伍陆柒捌玖"


def to_daxie(total: str) -> str:
    """测试用：小写金额 → 大写（壹仟零壹拾圆叁角、柒佰柒拾柒圆整），一亿以下。"""
    yuan, cents = total.split(".")
    n = int(yuan)
    out = ""
    for unit_big, chunk in (("万", n // 10000), ("", n % 10000)):
        if not chunk and unit_big:
            continue
        part, zero = "", False
        for unit, digit in (
            ("仟", chunk // 1000),
            ("佰", chunk // 100 % 10),
            ("拾", chunk // 10 % 10),
            ("", chunk % 10),
        ):
            if digit:
                part += ("零" if zero and part else "") + _CN[digit] + unit
                zero = False
            else:
                zero = True
        if out and chunk < 1000 and part:
            part = "零" + part
        out += part + unit_big
    out = (out or "零") + "圆"
    j, f = int(cents[0]), int(cents[1])
    if not j and not f:
        return out + "整"
    if j:
        out += _CN[j] + "角"
    elif n:
        out += "零"
    return out + (_CN[f] + "分" if f else "")


AUTO = "auto"


def _lines(
    no: str, date: str, item: str, subtotal: str, tax: str, total: str, daxie: str | None = AUTO
) -> list[tuple[int, int, str]]:
    rows = [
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
        (400, 625, f"（小写）¥{total}"),
        (60, 580, "开票人：测试"),
    ]
    if daxie is not None:
        rows.insert(-2, (180, 625, to_daxie(total) if daxie == AUTO else daxie))
    return rows


def itinerary_lines(
    *, no: str, fare: str, fuel: str, tax: str, fund: str, total: str, flight_date: str, issue_date: str, legs: int = 1
) -> list[tuple[int, int, str]]:
    """仿航空运输电子客票行程单（虚构）：没有大写、没有价税合计，金额只在「合计」那一列。"""
    rows = [
        (150, 800, "电子发票（航空运输电子客票行程单）"),
        (380, 785, f"发票号码: {no}"),
        (30, 765, "旅客姓名"),
        (200, 765, "有效身份证件号码"),
        (30, 752, "测试旅客"),
        (200, 752, "000000********0000"),
        (120, 735, "承运人"),
        (170, 735, "航班号"),
        (260, 735, "日期"),
        (320, 735, "时间"),
    ]
    y = 720
    for i in range(legs):
        rows += [(30, y, "自: 甲地" if i == 0 else "至: 乙地"), (120, y, "测试航空"), (170, y, f"TS{100 + i}")]
        rows += [(260, y, flight_date if i == 0 else "2026年12月30日"), (320, y, "17:20")]
        y -= 15
    rows += [
        (30, 650, "票价"),
        (110, 650, "燃油附加费"),
        (190, 650, "增值税税率"),
        (250, 650, "增值税税额"),
        (330, 650, "民航发展基金"),
        (410, 650, "其他税费"),
        (490, 650, "合计"),
        (30, 635, "至:"),
        (80, 635, f"CNY {fare}"),
        (140, 635, f"CNY {fuel}"),
        (200, 635, "9%"),
        (250, 635, f"CNY {tax}"),
        (330, 635, f"CNY {fund}"),
        (410, 635, "CNY 0.00"),
        (490, 635, f"CNY {total}"),
        (30, 615, "电子客票号码: 0000000000000"),
        (200, 615, "保险费: 0.00"),
        (300, 600, "填开单位:测试航空股份有限公司"),
        (450, 600, f"填开日期: {issue_date}"),
        (30, 585, "购买方名称: 测试购买方有限公司"),
    ]
    return rows


def rail_lines(
    *, no: str, fare: str, ride_date: str, issue_date: str, extra: tuple[str, ...] = ()
) -> list[tuple[int, int, str]]:
    """仿铁路电子客票（虚构）：金额是票价，日期取乘车日期。
    extra：票面下方多出的几行（「电子客票号… 始发改签」、退票费等）。"""
    return [
        (180, 800, "电子发票（铁路电子客票）"),
        (380, 800, f"发票号码:{no}"),
        (380, 785, f"开票日期:{issue_date}"),
        (60, 740, "甲站"),
        (200, 740, "G0001"),
        (340, 740, "乙站"),
        (60, 720, f"{ride_date} 08:00开"),
        (300, 720, "05车01A号"),
        (60, 700, f"票价: ￥{fare}"),
        (300, 700, "二等座"),
        (60, 680, "0000000000****0000 测试旅客"),
        (60, 650, "购买方名称:测试购买方有限公司"),
        *((60, 630 - 15 * i, t) for i, t in enumerate(extra)),
    ]


RAIL_NO = "44444444444444444444"
# 二维码按真票的结构合成（01,51,,20 位号码,金额,开票日 YYYYMMDD,,4 位校验码），内容全虚构
RAIL_QR = f"01,51,,{RAIL_NO},502.00,20261031,,AB12"
RAIL_GB1 = rail_lines(
    no=RAIL_NO,
    fare="502.00",
    ride_date="2026年10月30日",
    issue_date="2026年10月31日",
    extra=("电子客票号:0000000000000000000000000   始发改签",),
)


def _qr_image(text: str, scale: int = 4) -> tuple[bytes, int]:
    """二维码灰度图：每个模块 scale×scale 像素，四周留 4 个模块的白边。scale 大 = 模拟扫描页、照片里的大图。"""
    m = segno.make(text, error="m", micro=False).matrix
    quiet = 4
    n = (len(m) + 2 * quiet) * scale
    span = range(-quiet, len(m) + quiet)
    rows = []
    for my in span:
        if 0 <= my < len(m):
            row = b"".join((b"\x00" if 0 <= mx < len(m) and m[my][mx] else b"\xff") * scale for mx in span)
        else:
            row = b"\xff" * n
        rows.append(row * scale)
    return b"".join(rows), n


def make_pdf(
    *,
    no: str = NO,
    date: str = "2026年11月23日",
    item: str = "*生产生活服务*住宿费",
    subtotal: str = "269.01",
    tax: str = "16.14",
    total: str = "285.15",
    daxie: str | None = AUTO,
    qr: str | None = QR_OK,
    lines: list[tuple[int, int, str]] | None = None,
    pages: list[tuple[list[tuple[int, int, str]], object]] | None = None,
    gb1: bool = False,
) -> bytes:
    """一页普通发票（默认）；lines 换成别的版式（行程单、客票）；pages 每页一张票（多张票合在一个 PDF 里）。
    gb1：字体换成不嵌入、没有 ToUnicode 的 UniGB-UCS2-H（见文件开头）。"""
    if pages is None:
        pages = [(lines if lines is not None else _lines(no, date, item, subtotal, tax, total, daxie), qr)]
    chars = sorted({c for rows, _ in pages for _, _, t in rows for c in t})
    cid = {c: i + 1 for i, c in enumerate(chars)}
    objs: dict[int, bytes] = {}
    kids = []
    nxt = 10
    for rows, code in pages:
        page_id, content_id = nxt, nxt + 1
        nxt += 2
        content = []
        for x, y, t in rows:
            # UniGB-UCS2-H：字符码就是 UCS-2（这里的字都在基本平面）
            hexs = "".join(f"{ord(c) if gb1 else cid[c]:04X}" for c in t)
            content.append(f"BT /F1 10 Tf {x} {y} Td <{hexs}> Tj ET")
        # 一页的二维码：None、一段文字，或几张（文字, 每模块像素）——第 2 张起放在别的位置
        codes = [] if code is None else code if isinstance(code, list) else [code]
        refs = []
        for k, one in enumerate(codes, 1):
            text, scale = one if isinstance(one, tuple) else (one, 4)
            img, n = _qr_image(text, scale)
            content.append(f"q 80 0 0 80 {40 + 100 * (k - 1)} 520 cm /Q{k} Do Q")
            data = zlib.compress(img)
            objs[nxt] = (
                f"<< /Type /XObject /Subtype /Image /Width {n} /Height {n} /ColorSpace /DeviceGray "
                f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>\nstream\n".encode()
                + data
                + b"\nendstream"
            )
            refs.append(f"/Q{k} {nxt} 0 R")
            nxt += 1
        xobj = f"/XObject << {' '.join(refs)} >>" if refs else ""
        stream = "\n".join(content).encode()
        objs[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 5 0 R >> {xobj} >> /Contents {content_id} 0 R >>"
        ).encode()
        objs[content_id] = f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        kids.append(f"{page_id} 0 R")
    bf = "\n".join(f"<{cid[c]:04X}> <{ord(c):04X}>" for c in chars)
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        f"{len(chars)} beginbfchar\n{bf}\nendbfchar\n"
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    ).encode()
    if gb1:
        font = {
            5: b"<< /Type /Font /Subtype /Type0 /BaseFont /TestSong /Encoding /UniGB-UCS2-H "
            b"/DescendantFonts [6 0 R] >>",
            6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TestSong "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> /FontDescriptor 9 0 R /DW 1000 "
            # 半角的字（数字、字母、标点：Adobe-GB1 的 CID 1-95、814-939）半个字宽，不然一行太长、出了页面
            b"/W [1 95 500 814 939 500] >>",
        }
    else:
        font = {
            5: b"<< /Type /Font /Subtype /Type0 /BaseFont /TestSong /Encoding /Identity-H "
            b"/DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
            6: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TestSong "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            b"/FontDescriptor 9 0 R /DW 600 >>",
            7: f"<< /Length {len(cmap)} >>\nstream\n".encode() + cmap + b"\nendstream",
        }
    objs.update(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode(),
            **font,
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
    *,
    no: str = NO,
    date: str = "2026年11月23日",
    item: str = "*餐饮服务*餐饮服务",
    total: str = "128.00",
    daxie: str | None = AUTO,
) -> bytes:
    texts = ["电子发票（普通发票）", "发票号码：", no, "开票日期：", date, item, "价税合计（大写）"]
    texts += [to_daxie(total) if daxie == AUTO else daxie or "", "（小写）", f"¥{total}"]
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


def e2e_fixtures() -> dict[str, bytes]:
    """tests/fixtures 里给镜像自检和 e2e 用的合成发票（文件名 → 内容）；test_invoice 核对文件和这里一致。"""
    transport = dict(no="22222222222222222222", date="2026年11月24日", item="*运输服务*客运服务费")
    transport |= dict(
        subtotal="117.43", tax="10.57", total="128.00", qr="01,32,,22222222222222222222,128.00,20261124,,EF01"
    )
    return {
        "invoice_synthetic.pdf": make_pdf(),
        "invoice_synth_transport.pdf": make_pdf(**transport),
        # 只有小写、没有大写、没有二维码：只有一个金额来源，不填
        "invoice_synth_noamount.pdf": make_pdf(no="33333333333333333333", daxie=None, qr=None),
        # 铁路电子客票（PR-R）：中文字体不嵌入、没有 ToUnicode（Adobe-GB1），镜像里要有 poppler-data 才读得出
        "invoice_synth_rail_gb1.pdf": make_pdf(lines=RAIL_GB1, qr=RAIL_QR, gb1=True),
        "invoice_synth_multi.pdf": make_pdf(
            pages=[
                (_lines(NO, "2026年11月23日", "*生产生活服务*住宿费", "269.01", "16.14", "285.15"), QR_OK),
                (
                    _lines(
                        "22222222222222222222", "2026年11月24日", "*运输服务*客运服务费", "117.43", "10.57", "128.00"
                    ),
                    "01,32,,22222222222222222222,128.00,20261124,,EF01",
                ),
            ]
        ),
    }


if __name__ == "__main__":  # python -m tests.invoice_fixtures tests/fixtures
    from pathlib import Path

    for name, data in e2e_fixtures().items():
        (Path(sys.argv[1]) / name).write_bytes(data)
