"""发票打印版（PR-Y）用的假票据：长得像全电发票、铁路电子客票、付款截图，内容全是编的（仓库公开）。

`python -m tests.print_fixtures <输出目录>` 出一份样张 sample.pdf。
"""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
from pathlib import Path

import pikepdf
import segno
from PIL import Image, ImageDraw
from reportlab.lib.colors import Color
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from app.export import invoice_print as ip

W, H = 609.4, 396.8  # 全电发票的页面：215 × 140 毫米
RED = Color(0.75, 0.1, 0.1)


def font() -> str:
    try:
        pdfmetrics.getFont("label")
        return "label"
    except KeyError:
        return ip._font()


def qr_text(no: str, amount: str = "100.00") -> str:
    return f"01,32,,{no},{amount},20261209,,ABCD"


def _qr(text: str) -> ImageReader:
    b = io.BytesIO()
    segno.make(text, error="m", micro=False).save(b, kind="png", scale=4, border=2)
    b.seek(0)
    return ImageReader(b)


def _invoice(c: Canvas, no: str, item: str, amount: str, title: str, seal: bool) -> None:
    f = font()
    c.setStrokeColor(RED)
    c.setFillColor(RED)
    c.setFont(f, 20)
    c.drawCentredString(W / 2, H - 42, title)
    c.line(W / 2 - 110, H - 50, W / 2 + 110, H - 50)
    c.drawImage(_qr(qr_text(no, amount)), 24, H - 88, 68, 68)
    c.setFont(f, 9)
    c.drawString(W - 190, H - 36, "发票号码：")
    c.drawString(W - 190, H - 54, "开票日期：")
    for y in (H - 96, H - 160, 120, 92, 40):
        c.line(24, y, W - 24, y)
    for x in (24, W - 24):
        c.line(x, H - 96, x, 40)
    c.line(W / 2, H - 96, W / 2, H - 160)
    for x, t in ((32, "购买方名称："), (W / 2 + 8, "销售方名称：")):
        c.drawString(x, H - 118, t)
        c.drawString(x, H - 146, "统一社会信用代码：")
    for x, t in ((60, "项目名称"), (230, "规格型号"), (320, "数量"), (400, "金额"), (480, "税率"), (540, "税额")):
        c.drawString(x, H - 176, t)
    c.drawString(32, 102, "价税合计（大写）")
    c.drawString(380, 102, "（小写）")
    c.drawString(32, 62, "备注")
    c.setFillGray(0)
    c.drawString(W - 140, H - 36, no)
    c.drawString(W - 140, H - 54, "2026年12月09日")
    for x in (92, W / 2 + 68):
        c.drawString(x, H - 118, "虚构测试公司（样张）")
        c.drawString(x + 30, H - 146, "91320000TEST00000X")
    c.drawString(40, H - 196, item)
    c.drawString(325, H - 196, "1")
    c.drawString(400, H - 196, amount)
    c.drawString(480, H - 196, "6%")
    c.drawString(430, 102, "¥" + amount)
    if seal:
        c.setStrokeColor(RED)
        c.setFillColor(RED)
        c.ellipse(W / 2 - 45, H - 78, W / 2 + 45, H - 18)


def _sig_seal(pdf: pikepdf.Pdf, page) -> None:
    """发票专用章做成「签名」批注（真票常见）：只有批注有外观，页面内容里没有。左下角一个实心绿块，好认。"""
    ap = pdf.make_stream(b"0 0.6 0 rg 0 0 60 40 re f", Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Form)
    ap.BBox = [0, 0, 60, 40]
    page.obj.Annots = pdf.make_indirect([
        pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Sig,
            T=pikepdf.String("seal"), F=132, Rect=[500, 45, 560, 85], AP=pikepdf.Dictionary(N=ap),
        ))
    ])  # fmt: skip


def invoice_pdf(
    no: str,
    *,
    item: str = "*生产生活服务*住宿费",
    amount: str = "558.00",
    title: str = "电子发票（普通发票）",
    pages: int = 1,
    rotate: int = 0,
    sig: bool = False,
    a4: bool = False,
    password: str = "",
) -> bytes:
    """`rotate`：页面内容横着放、再用 /Rotate 转正（阅读器里看是正的）。`a4`：竖版 A4，票在上半页。"""
    b = io.BytesIO()
    c = Canvas(b, pagesize=(595.3, 841.9) if a4 else (W, H))
    for i in range(pages):
        if a4:
            c.translate(0, 841.9 - H * 0.95 - 10)
            c.scale(0.95, 0.95)
        _invoice(c, no if i == 0 else f"{int(no) + i:020d}", item, amount, title, seal=not sig)
        c.showPage()
    c.save()
    out = io.BytesIO()
    # 横放的内容从另一份里取：表单对象写文件时才读原页内容，不能从正在改的这一页取
    with pikepdf.open(io.BytesIO(b.getvalue())) as pdf, pikepdf.open(io.BytesIO(b.getvalue())) as src:
        for page, orig in zip(pdf.pages, src.pages, strict=True):
            if sig:
                _sig_seal(pdf, page)
            if rotate:
                form = pdf.copy_foreign(orig.as_form_xobject())
                m = {90: f"0 1 -1 0 {H} 0", 270: f"0 -1 1 0 0 {W}", 180: f"-1 0 0 -1 {W} {H}"}[rotate]
                page.obj.Contents = pdf.make_stream(f"q {m} cm /F Do Q".encode())
                page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(F=form))
                page.obj.MediaBox = [0, 0, H, W] if rotate % 180 else [0, 0, W, H]
                page.obj.Rotate = rotate
        enc = pikepdf.Encryption(owner=password, user=password) if password else None
        pdf.save(out, encryption=enc) if enc else pdf.save(out)
    return out.getvalue()


def _raster(pdf: bytes, dpi: int = 150) -> Image.Image:
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.pdf").write_bytes(pdf)
        subprocess.run(["pdftoppm", "-r", str(dpi), "-singlefile", f"{d}/a.pdf", f"{d}/a"], check=True)
        return Image.open(f"{d}/a.ppm").convert("RGB")


def photo(no: str, *, turn: int = 0, exif: int | None = None, fmt: str = "JPEG", **kw) -> bytes:
    """发票照片：像素逆时针转 `turn` 度；`exif` 写进 Orientation。"""
    im = _raster(invoice_pdf(no, **kw)).rotate(turn, expand=True)
    b = io.BytesIO()
    if exif:
        e = Image.Exif()
        e[0x0112] = exif
        im.save(b, fmt, quality=88, exif=e)
    else:
        im.save(b, fmt, quality=88)
    return b.getvalue()


def scan_pdf(no: str, turn: int) -> bytes:
    """扫描件：PDF 里就一张横着放的大图，PDF 自己没有旋转标记。"""
    im = _raster(invoice_pdf(no)).rotate(turn, expand=True)
    b = io.BytesIO()
    im.save(b, "PDF", resolution=150)
    return b.getvalue()


def screenshot(lines: list[str], size: tuple[int, int] = (738, 1600), fmt: str = "JPEG") -> bytes:
    """付款截图：白底，几行字。"""
    from PIL import ImageFont

    im = Image.new("RGB", size, "#f2f4f7")
    d = ImageDraw.Draw(im)
    f = lambda n: next((ImageFont.truetype(p, n, index=i) for p, i in ip.FONTS if Path(p).exists()), None)  # noqa: E731
    d.rectangle((0, 0, size[0], 130), fill="#0f7b64")
    d.text((40, 45), lines[0], font=f(44), fill="white")
    for i, t in enumerate(lines[1:]):
        d.rectangle((30, 180 + i * 130, size[0] - 30, 290 + i * 130), fill="white")
        d.text((60, 210 + i * 130), t, font=f(36), fill="#111827")
    b = io.BytesIO()
    im.save(b, fmt, quality=88)
    return b.getvalue()


def sample(out: Path) -> dict:
    """给黄总看的样张：两页发票（含横着拍的照片、一张 OFD），一页付款截图。"""
    out.mkdir(parents=True, exist_ok=True)
    rail = dict(title="电子发票（铁路电子客票）", item="二等座 07车08F号")

    def pay(to: str, amount: str) -> list[str]:
        return ["账单详情", to, f"支付金额  -{amount}", "支付方式  零钱", "2026年12月9日 18:20", "交易单号  测试 0001"]

    def inv(n: int, amount: str, label: str, **kw) -> tuple[str, str, bytes, str]:
        return "invoice", "pdf", invoice_pdf(f"2632000000000000000{n}", amount=amount, **kw), label

    meal = photo("26320000000000000005", turn=90, amount="380.00", item="*餐饮服务*餐费")
    files = [
        inv(1, "575.00", "南京 2026-12-08", **rail),
        inv(2, "128.72", "南京 2026-12-09 高速过路费", item="*经营租赁*通行费"),
        inv(3, "558.00", "南京 2026-12-10 住宿"),
        inv(4, "502.00", "南京 2026-12-11", **rail),
        ("invoice", "jpg", meal, "苏州 2026-12-21 客户餐"),
        inv(6, "96.00", "苏州 2026-12-21 打车", item="*运输服务*客运服务费"),
        ("invoice", "ofd", b"PK\x03\x04", "苏州 2026-12-22 打车"),
        inv(8, "64.00", "苏州 2026-12-22 停车", item="*经营租赁*停车费"),
        ("other", "jpg", screenshot(pay("测试便利店", "42.50")), "南京 2026-12-10 买水"),
        ("other", "jpg", screenshot(pay("无锡测试餐厅", "380.00")), "苏州 2026-12-21 客户餐"),
        ("other", "jpg", screenshot(pay("测试停车场", "64.00")), "苏州 2026-12-22 停车"),
    ]  # fmt: skip
    n = {"invoice": 0, "other": 0}
    folder = {"invoice": "发票", "other": "其他凭证"}
    items = []
    for k, (group, ext, data, label) in enumerate(files):
        n[group] += 1
        p = out / f"in{k}.{ext}"
        p.write_bytes(data)
        no = f"{n[group]:02d}"
        items.append(ip.PrintItem(group, str(p), ext, f"{folder[group]}/{no}_{label.split()[0]}.{ext}", no, label))
    return ip.make(items, out / "sample.pdf", out)


if __name__ == "__main__":
    print(sample(Path(sys.argv[1])))
