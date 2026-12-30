"""发票打印版 PDF（PR-Y，黄总 12/29）：2×2 排版、顺序、转正、多页、截图另起页、排不进来的写明，二维码真扫。"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import time
import zipfile
import zlib

import pikepdf
import pytest
import zxingcpp
from PIL import Image

from app import db, storage
from app.export import invoice_print as ip

from . import print_fixtures as fx
from .invoice_fixtures import make_ofd, make_pdf
from .ledger_helpers import local_entry, new_car_trip, new_trip, trip_entry, upload_nav, uploaded
from .test_settle import MONTH, download, generated, set_header, unzip

NO = "2632000000000000{:04d}"


def item(tmp, k: int, data: bytes, ext: str, group=ip.INVOICE, label=None) -> ip.PrintItem:
    p = tmp / f"{group}{k}.{ext}"
    p.write_bytes(data)
    return ip.PrintItem(group, str(p), ext, f"{group}/{k:02d}.{ext}", f"{k:02d}", label or f"测试客户{k} 2026-12-09")


def run(tmp, items) -> tuple[dict, list[Image.Image], list[str]]:
    """排好 → (结果, 每页 200 dpi 的图, 每页文字)。"""
    if not shutil.which("pdftoppm"):
        pytest.skip("本机没装 poppler")
    out = tmp / "out.pdf"
    info = ip.make(items, out, tmp)
    subprocess.run(["pdftoppm", "-r", "200", str(out), str(tmp / "pg")], check=True)
    imgs = [Image.open(p).convert("RGB") for p in sorted(tmp.glob("pg-*.ppm"))]
    texts = [
        subprocess.run(
            ["pdftotext", "-f", str(i + 1), "-l", str(i + 1), str(out), "-"], capture_output=True, text=True
        ).stdout
        for i in range(len(imgs))
    ]  # fmt: skip
    with pikepdf.open(out) as pdf:
        assert len(pdf.pages) == info["pages"] == len(imgs)
        for page in pdf.pages:
            assert [round(float(v)) for v in page.mediabox] == [0, 0, 842, 595]  # A4 横向
    return info, imgs, texts


def codes(img: Image.Image) -> list[tuple[str, int, float, float]]:
    """这一页扫出来的发票二维码：[(号码, 朝向, 中心 x, 中心 y)]，坐标是占页宽、页高的比例。"""
    out = []
    for c in zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.QRCode):
        q = c.position
        xs = [p.x for p in (q.top_left, q.top_right, q.bottom_left, q.bottom_right)]
        ys = [p.y for p in (q.top_left, q.top_right, q.bottom_left, q.bottom_right)]
        out.append(
            (c.text.split(",")[3], round(c.rotation / 90) % 4, sum(xs) / 4 / img.width, sum(ys) / 4 / img.height)
        )
    return out


def quadrant(x: float, y: float) -> int:
    return (y > 0.5) * 2 + (x > 0.5)


def test_four_per_page_in_order_and_qr_scans(tmp_path):
    """6 张：第 1 页左上、右上、左下、右下各一张，第 2 页接着放；顺序不变，二维码都扫得出、都是正的。"""
    items = [item(tmp_path, k, fx.invoice_pdf(NO.format(k)), "pdf") for k in range(1, 7)]
    info, imgs, texts = run(tmp_path, items)
    assert info == {"pages": 2, "skipped": []}
    got = [{quadrant(x, y): (no, o) for no, o, x, y in codes(im)} for im in imgs]
    assert got == [{q: (NO.format(q + 1), 0) for q in range(4)}, {0: (NO.format(5), 0), 1: (NO.format(6), 0)}]
    assert "发票 01 测试客户1 2026-12-09" in texts[0] and "发票 06" in texts[1]


def test_pdf_stays_vector_and_ratio_kept(tmp_path):
    """PDF 发票是矢量嵌进去的（文字还能抽出来，没有整页的大图），等比缩放，不出纸边 8 毫米。"""
    info, [img], [text] = run(tmp_path, [item(tmp_path, 1, fx.invoice_pdf(NO.format(1)), "pdf")])
    assert "电子发票（普通发票）" in text and NO.format(1) in text and "*生产生活服务*住宿费" in text
    lst = subprocess.run(["pdfimages", "-list", str(tmp_path / "out.pdf")], capture_output=True, text=True).stdout
    assert all(int(r.split()[3]) < 400 for r in lst.splitlines()[2:] if r.strip())  # 只有二维码那张小图
    # 二维码在票面上是 68 磅见方：缩放后宽高仍相等，比例 = 格宽 / 票宽
    [c] = zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.QRCode)
    q, dpi = c.position, 200 / 72
    w, h = (q.top_right.x - q.top_left.x) / dpi, (q.bottom_left.y - q.top_left.y) / dpi
    assert abs(w - h) < 1
    ink = Image.eval(img.convert("L"), lambda v: 255 if v < 200 else 0).getbbox()
    margin = 8 / 25.4 * 200 - 2
    assert ink[0] >= margin and ink[1] >= margin


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_pdf_rotate_flag(tmp_path, rotate):
    info, [img], _ = run(tmp_path, [item(tmp_path, 1, fx.invoice_pdf(NO.format(1), rotate=rotate), "pdf")])
    [(no, o, x, y)] = codes(img)
    assert (no, o, quadrant(x, y)) == (NO.format(1), 0, 0)
    assert x < 0.15 and y < 0.2  # 二维码在票的左上角


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_sideways_photo_is_turned_upright(tmp_path, turn):
    """照片横着、倒着拍，没有 EXIF：按二维码的朝向转正。"""
    info, [img], _ = run(tmp_path, [item(tmp_path, 1, fx.photo(NO.format(1), turn=turn), "jpg")])
    [(no, o, x, y)] = codes(img)
    assert (no, o, quadrant(x, y)) == (NO.format(1), 0, 0) and x < 0.15 and y < 0.2


@pytest.mark.parametrize(("exif", "turn"), [(6, 90), (8, 270), (3, 180), (6, 0)])
def test_photo_exif(tmp_path, exif, turn):
    """EXIF 说的方向；最后一例是 EXIF 乱写（像素本来就是正的）：听二维码的。"""
    info, [img], _ = run(tmp_path, [item(tmp_path, 1, fx.photo(NO.format(1), turn=turn, exif=exif), "jpg")])
    [(no, o, x, y)] = codes(img)
    assert (no, o) == (NO.format(1), 0) and x < 0.15 and y < 0.2


@pytest.mark.parametrize("exif", [6, 8, 3])
def test_screenshot_exif_without_qr(tmp_path, exif):
    """没有二维码的照片只看 EXIF：转正后标题条在上面。"""
    turn = {6: 90, 8: 270, 3: 180}[exif]
    im = Image.open(io.BytesIO(fx.screenshot(["标题", "一行"]))).rotate(turn, expand=True)
    e, b = Image.Exif(), io.BytesIO()
    e[0x0112] = exif
    im.save(b, "JPEG", exif=e)
    _, [img], _ = run(tmp_path, [item(tmp_path, 1, b.getvalue(), "jpg", ip.OTHER)])
    green = Image.eval(img.split()[0], lambda v: 255 if v < 60 else 0).getbbox()  # 标题条 #0f7b64 的红色通道
    assert green[1] < img.height * 0.3 and green[3] < img.height * 0.35 and green[2] - green[0] > green[3] - green[1]


def test_sideways_scan_pdf(tmp_path):
    """扫描件 PDF 横着放、自己没标旋转：也转正。"""
    info, [img], _ = run(tmp_path, [item(tmp_path, 1, fx.scan_pdf(NO.format(1), 90), "pdf")])
    [(no, o, x, y)] = codes(img)
    assert (no, o, quadrant(x, y)) == (NO.format(1), 0, 0)


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_sideways_invoice_on_landscape_paper(tmp_path, turn):
    """纸是横的、票在上面侧着或倒着（扫描时放歪了）：也按二维码转正（PR #32 Codex 第 1 轮）。"""
    im = fx._raster(fx.invoice_pdf(NO.format(1))).rotate(turn, expand=True)
    paper = Image.new("RGB", (1900, 1330), "white")
    im.thumbnail((1800, 1280))
    paper.paste(im, ((1900 - im.width) // 2, 25))
    b = io.BytesIO()
    paper.save(b, "PDF", resolution=150)
    _, [img], _ = run(tmp_path, [item(tmp_path, 1, b.getvalue(), "pdf")])
    [(no, o, *_)] = codes(img)
    assert (no, o) == (NO.format(1), 0)


def test_long_pdf_is_laid_out_in_full(tmp_path, monkeypatch):
    """301 页的 PDF 每页都排；整份的总页数超了上限才停，后面的写明。"""
    items = [
        item(tmp_path, 1, fx.invoice_pdf(NO.format(1), pages=301), "pdf"),
        item(tmp_path, 2, fx.invoice_pdf(NO.format(99)), "pdf"),
    ]
    assert ip.make(items, tmp_path / "o.pdf", tmp_path) == {"pages": 76, "skipped": []}
    monkeypatch.setattr(ip, "PDF_PAGES_MAX", 5)
    work = tmp_path / "w"
    work.mkdir()
    info = ip.build(items, tmp_path / "o.pdf", work)
    assert info["pages"] == 2
    assert [x["reason"] for x in info["skipped"]] == ["PDF 有 301 页，只排了前 5 页", "附件的总页数太多，排不下了"]


def test_every_page_of_multipage_pdf(tmp_path):
    items = [
        item(tmp_path, 1, fx.invoice_pdf(NO.format(1), pages=3), "pdf"),
        item(tmp_path, 2, fx.invoice_pdf(NO.format(9)), "pdf"),
    ]
    info, [img], [text] = run(tmp_path, items)
    assert {quadrant(x, y): int(no[-4:]) for no, _, x, y in codes(img)} == {0: 1, 1: 2, 2: 3, 3: 9}
    assert "第 3/3 页" in text


def test_seal_in_signature_annotation_is_kept(tmp_path):
    """电子签章是「签名」批注时也印得出来（夹具里是一块绿色）。"""
    _, [img], _ = run(tmp_path, [item(tmp_path, 1, fx.invoice_pdf(NO.format(1), sig=True), "pdf")])
    r, g, b = img.split()
    small = img.resize((img.width // 4, img.height // 4))
    assert sum(1 for p in small.get_flattened_data() if p[1] > 120 and p[0] < 60 and p[2] < 60) > 50


def test_portrait_a4_invoice_takes_half_a_page(tmp_path):
    """竖版 A4 发票占半页，二维码照样扫得出；后面的横版接着放，顺序不倒。"""
    items = [
        item(tmp_path, 1, fx.invoice_pdf(NO.format(1)), "pdf"),
        item(tmp_path, 2, fx.invoice_pdf(NO.format(2), a4=True), "pdf"),
        item(tmp_path, 3, fx.invoice_pdf(NO.format(3)), "pdf"),
        item(tmp_path, 4, fx.invoice_pdf(NO.format(4), a4=True), "pdf"),
    ]
    _, imgs, _ = run(tmp_path, items)
    assert [{int(no[-4:]) for no, *_ in codes(im)} for im in imgs] == [{1, 2, 3}, {4}]


def test_screenshots_on_their_own_pages(tmp_path):
    """截图不和发票混排：发票 1 张占一页，5 张截图另起两页（4 + 1）；导航截图再另起。"""
    shot = fx.screenshot(["付款", "一行字"])
    items = [item(tmp_path, k, shot, "jpg", ip.OTHER) for k in range(1, 6)]
    items.append(item(tmp_path, 1, fx.invoice_pdf(NO.format(1)), "pdf"))
    items.append(item(tmp_path, 1, fx.screenshot(["导航"], (1600, 900), "PNG"), "png", ip.NAV))
    info, imgs, texts = run(tmp_path, items)
    kinds = [set(re.findall(r"^(发票|凭证|导航) \d\d", t, re.M)) for t in texts]
    assert kinds == [{"发票"}, {"凭证"}, {"凭证"}, {"导航"}]
    assert info["skipped"] == []
    # 印出来的宽度不小于手机屏幕（约 65 毫米）
    green = Image.eval(imgs[1].split()[0], lambda v: 255 if v < 60 else 0).crop(
        (0, 0, imgs[1].width // 4, imgs[1].height)
    )
    x0, _, x1, _ = green.getbbox()
    assert (x1 - x0) / 200 * 25.4 > 60


def test_unreadable_files_are_named_in_place(tmp_path):
    """OFD、坏图、半截图、坏 PDF、有密码的 PDF：原位置写明哪一笔、为什么，结果里也列出来；别的照排。"""
    ok = fx.invoice_pdf(NO.format(1))
    bad = [
        (make_ofd(), "ofd", "OFD 格式排不进来"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 200, "jpg", "图片打不开，可能传坏了"),
        (fx.photo(NO.format(2))[:20000], "jpg", "图片打不开，可能传坏了"),
        (b"%PDF-1.4\n" + b"junk" * 50, "pdf", "PDF 打不开，可能传坏了"),
        (fx.invoice_pdf(NO.format(3), password="x"), "pdf", "PDF 有密码"),
    ]
    items = [item(tmp_path, 1, ok, "pdf")]
    items += [item(tmp_path, k, d, ext) for k, (d, ext, _) in enumerate(bad, 2)]
    items.append(item(tmp_path, 9, fx.invoice_pdf(NO.format(9)), "pdf"))
    info, imgs, texts = run(tmp_path, items)
    assert [(x["name"], x["reason"]) for x in info["skipped"]] == [
        (i.name, b[2]) for i, b in zip(items[1:6], bad, strict=True)
    ]
    assert info["pages"] == 2
    text = "".join(texts)
    assert text.count("这一张没排进来，请单独打印") == 5
    for i, b in zip(items[1:6], bad, strict=True):
        assert i.name in text and b[2] in text and text.count(i.label) == 2  # 上方标注一次、框里一次
    assert {no for im in imgs for no, *_ in codes(im)} == {NO.format(1), NO.format(9)}


def test_big_images_are_shrunk_or_named(tmp_path):
    """大图：4800 万像素的 JPEG 缩着解、照排；1200 万像素带透明的 PNG 缩一半；只能整张解的超大图写明。"""
    src = fx._raster(fx.invoice_pdf(NO.format(1)))
    big, png, prog = io.BytesIO(), io.BytesIO(), io.BytesIO()
    src.resize((8800, 5400)).save(big, "JPEG", quality=60)
    src.resize((4300, 2800)).convert("RGBA").save(png, "PNG", compress_level=1)
    src.resize((4600, 3000)).save(prog, "JPEG", quality=60, progressive=True)
    items = [
        item(tmp_path, 1, big.getvalue(), "jpg"),
        item(tmp_path, 2, png.getvalue(), "png"),
        item(tmp_path, 3, prog.getvalue(), "jpg"),
    ]
    info, [img], _ = run(tmp_path, items)
    assert [quadrant(x, y) for *_, x, y in sorted(codes(img), key=lambda c: c[2])] == [0, 1]
    assert [(x["name"], x["reason"]) for x in info["skipped"]] == [("invoice/03.jpg", "图片太大")]
    with pikepdf.open(tmp_path / "out.pdf") as pdf:  # 手机预览单张图最多 1600 万像素
        for o in pdf.objects:
            if isinstance(o, pikepdf.Stream) and o.get("/Subtype") == "/Image":
                assert int(o.Width) * int(o.Height) <= ip.PIXELS_FULL


@pytest.mark.parametrize("turn", [0, 90])
def test_huge_scan_in_pdf_can_be_previewed(tmp_path, turn):
    """600 dpi 的扫描件：手机预览会跳过超过 1600 万像素的图，所以换成画好的一张小一点的图；照样转正、扫得出。"""
    im = fx._raster(fx.invoice_pdf(NO.format(1))).convert("L").resize((5600, 3640)).rotate(turn, expand=True)
    b = io.BytesIO()
    im.save(b, "PDF", resolution=600)
    items = [item(tmp_path, 1, b.getvalue(), "pdf"), item(tmp_path, 2, fx.invoice_pdf(NO.format(2)), "pdf")]
    info, [img], [text] = run(tmp_path, items)
    assert info["skipped"] == [] and "发票 01" in text
    assert {quadrant(x, y): (no, o) for no, o, x, y in codes(img)} == {0: (NO.format(1), 0), 1: (NO.format(2), 0)}
    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        sizes = [int(o.Width) * int(o.Height) for o in pdf.objects
                 if isinstance(o, pikepdf.Stream) and o.get("/Subtype") == "/Image"]  # fmt: skip
        assert 3_000_000 < max(sizes) <= ip.PIXELS_PREVIEW


def _hidden_scan(where: str) -> bytes:
    """一张 5100×6600 的图，藏在不同的地方：内容流里的内联图、批注外观、底纹、共用（继承）的资源。中间一个黑方块。"""
    w, h = 5100, 6600
    im = Image.new("L", (w, h), 255)
    im.paste(0, (w // 4, h // 4, w * 3 // 4, h * 3 // 4))
    data = zlib.compress(im.tobytes(), 1)
    N, D = pikepdf.Name, pikepdf.Dictionary
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(595, 842))
    page = pdf.pages[0].obj
    pic = pdf.make_stream(data, Type=N.XObject, Subtype=N.Image, Width=w, Height=h, ColorSpace=N.DeviceGray,
                          BitsPerComponent=8, Filter=N.FlateDecode)  # fmt: skip
    use = D(XObject=D(I=pic))
    if where == "inline":
        head = b"q 595 0 0 842 0 0 cm BI /W %d /H %d /CS /G /BPC 8 /F /Fl ID " % (w, h)
        page.Contents = pdf.make_stream(head + data + b" EI Q")
    elif where == "annot":
        ap = pdf.make_stream(b"595 0 0 842 0 0 cm /I Do", Type=N.XObject, Subtype=N.Form, Resources=use)
        ap.BBox = [0, 0, 595, 842]
        page.Annots = [D(Type=N.Annot, Subtype=N.Stamp, F=4, Rect=[0, 0, 595, 842], AP=D(N=ap))]
    elif where == "pattern":
        pat = pdf.make_stream(b"595 0 0 842 0 0 cm /I Do", PatternType=1, PaintType=1, TilingType=1, XStep=595,
                              YStep=842, Resources=use)  # fmt: skip
        pat.BBox = [0, 0, 595, 842]
        page.Resources = D(Pattern=D(P=pdf.make_indirect(pat)))
        page.Contents = pdf.make_stream(b"/Pattern cs /P scn 0 0 595 842 re f")
    else:
        page.Contents = pdf.make_stream(b"595 0 0 842 0 0 cm /I Do")
        del page["/Resources"]
        pdf.Root.Pages.Resources = use
    b = io.BytesIO()
    pdf.save(b)
    return b.getvalue()


@pytest.mark.parametrize("where", ["inline", "annot", "pattern", "inherited"])
def test_huge_image_anywhere_in_page_can_be_previewed(tmp_path, where):
    """大图不管写在 PDF 的哪里，排出来的都没有预览会跳过的图，内容也还在（PR #32 Codex 第 3 轮）。"""
    info, [img], _ = run(tmp_path, [item(tmp_path, 1, _hidden_scan(where), "pdf")])
    assert info["skipped"] == []
    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert 1_000_000 < ip._biggest_image(pdf.pages[0]) <= ip.PIXELS_PREVIEW
    x0, y0, x1, y1 = Image.eval(img.convert("L").crop((0, 60, *img.size)), lambda v: 255 if v < 90 else 0).getbbox()
    assert x1 - x0 > 400 and y1 - y0 > 600  # 黑方块


def test_one_bad_page_does_not_drop_the_others(tmp_path, monkeypatch):
    """三页的 PDF，第 2 页转换失败：只写明第 2 页，第 1、3 页照排。"""
    real = ip._biggest_image
    seen = []

    def big_second(page):
        seen.append(1)
        return 10**9 if len(seen) == 2 else real(page)

    def fail(*a):
        raise ip._Bad("里面的图片太大")

    monkeypatch.setattr(ip, "_biggest_image", big_second)
    monkeypatch.setattr(ip, "_page_image", fail)
    work = tmp_path / "w"
    work.mkdir()
    info = ip.build([item(tmp_path, 1, fx.invoice_pdf(NO.format(1), pages=3), "pdf")], tmp_path / "o.pdf", work)
    assert [x["reason"] for x in info["skipped"]] == ["第 2/3 页 里面的图片太大"]
    text = subprocess.run(["pdftotext", str(tmp_path / "o.pdf"), "-"], capture_output=True, text=True).stdout
    assert NO.format(1) in text and NO.format(3) in text and NO.format(2) not in text


def test_pages_not_checked_for_direction_are_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(ip, "TURN_SECONDS", -1)
    work = tmp_path / "w"
    work.mkdir()
    info = ip.build([item(tmp_path, 1, fx.invoice_pdf(NO.format(1), pages=3), "pdf")], tmp_path / "o.pdf", work)
    assert info == {"pages": 1, "skipped": [], "unchecked": 3}


def test_page_that_breaks_while_drawing_is_reported(tmp_path, monkeypatch):
    """看着能打开、嵌的时候才出错的那一张换成说明，同一页别的照排。"""
    items = [item(tmp_path, k, fx.invoice_pdf(NO.format(k)), "pdf") for k in (1, 2)]
    real = ip._open_pdf
    calls = []

    def flaky(path):
        calls.append(path)
        if path == items[1].path and calls.count(path) > 1:  # 第一次是数页数
            raise RuntimeError("boom")
        return real(path)

    monkeypatch.setattr(ip, "_open_pdf", flaky)
    work = tmp_path / "w"
    work.mkdir()
    info = ip.build(items, tmp_path / "o.pdf", work)
    assert info == {
        "pages": 1,
        "skipped": [{"name": items[1].name, "label": items[1].label, "reason": "文件内容有问题，排版时出错"}],
    }


def test_unembedded_chinese_font_and_long_label(tmp_path):
    """铁路电子客票那种中文字体不嵌入的 PDF 能排；标注太长就截短，不压到旁边。"""
    it = item(tmp_path, 1, make_pdf(gb1=True), "pdf", label="很长的客户名" * 20)
    info, _, [text] = run(tmp_path, [it])
    assert info["skipped"] == [] and "…" in text


# ---- 接到生成报销包里 ----


def test_generated_package_has_print_pdf(user_a):
    """zip 里有一份，单独下载是同一份；顺序跟 zip 里发票的编号一样；发票张数口径不变。"""
    c = user_a.client
    set_header(c)
    t = new_trip(c)
    late = trip_entry(c, t["id"], date="2026-11-12", description="住宿")
    early = trip_entry(c, t["id"], date="2026-11-11", description="高铁")
    uploaded(c, late["id"], fx.invoice_pdf(NO.format(2)), name="a.pdf")
    uploaded(c, early["id"], fx.invoice_pdf(NO.format(1)), name="b.pdf")
    uploaded(c, early["id"], fx.screenshot(["付款", "行"]), kind="other")
    uploaded(c, local_entry(c)["id"], make_ofd(), name="c.ofd")
    upload_nav(c, new_car_trip(c)["id"], fx.screenshot(["导航"], fmt="PNG"))
    s = generated(c)
    pdf = download(c, s["id"], "pdf")
    assert pdf.headers["content-type"] == "application/pdf"
    assert "fapiao_2026-11.pdf" in pdf.headers["content-disposition"]
    z = unzip(download(c, s["id"]).content)
    assert z[f"发票打印版_{MONTH}.pdf"] == pdf.content
    assert s["invoice_count"] == 3
    p = s["totals"]["print"]
    assert p["pages"] == 3
    [skip] = p["skipped"]
    assert skip["reason"] == "OFD 格式排不进来" and skip["name"] in z and "无锡测试公司 2026-11-05" in skip["label"]
    out = subprocess.run(["pdftotext", "-", "-"], input=pdf.content, capture_output=True).stdout.decode()
    names = [n for n in z if n.startswith("发票/") and n != "发票/"]
    labels = re.findall(r"^发票 (\d\d) (.*)$", out, re.M)
    assert [n for n, _ in labels] == [n[3:5] for n in names]
    # 每个编号上印的那一笔，就是 zip 里同一编号的那一笔
    for (_, label), name in zip(labels, names, strict=True):
        assert label.split()[1] == name.split("_")[-2]
    link = c.post(f"/api/settlements/{s['id']}/link", json={"file": "pdf"})
    assert link.status_code == 201 and link.json()["name"] == f"发票打印版_{MONTH}.pdf"


def test_no_attachments_no_print(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c)
    s = generated(c)
    assert s["totals"]["print"] is None and "pdf" not in [f["file"] for f in s["files"]]
    assert download(c, s["id"], "pdf").status_code == 404


def test_print_failure_does_not_block_the_package(user_a, monkeypatch, files_dir):
    """整份排不出来（子进程超时、被杀）：报销包照常生成，存档里记下失败，页面会写明；不留半截文件。"""
    c = user_a.client
    set_header(c)
    uploaded(c, local_entry(c)["id"], fx.invoice_pdf(NO.format(1)), name="a.pdf")
    monkeypatch.setattr(ip, "TIMEOUT", 0.01)
    s = generated(c)
    assert s["totals"]["print"] == {"failed": True, "reason": "附件太多或者太大，0.01 秒没排完"}
    assert "pdf" not in [f["file"] for f in s["files"]]
    with zipfile.ZipFile(io.BytesIO(download(c, s["id"]).content)) as z:
        assert not [n for n in z.namelist() if "打印版" in n]
    assert not list((files_dir / "tmp").iterdir())


def test_timeout_kills_the_whole_process_group(tmp_path, monkeypatch):
    """超时：子进程连同它起的 pdftoppm（这里用 sleep 代替）一起杀掉。"""
    pid = tmp_path / "pid"
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > {pid}\nwait\n")
    fake.chmod(0o755)
    monkeypatch.setattr(ip.sys, "executable", str(fake))
    monkeypatch.setattr(ip, "TIMEOUT", 1)
    with pytest.raises(ip.PrintFailed):
        ip.make([], tmp_path / "o.pdf", tmp_path)
    for _ in range(50):
        st = subprocess.run(["ps", "-o", "stat=", "-p", pid.read_text().strip()], capture_output=True, text=True).stdout
        if not st.strip() or st.strip().startswith("Z"):
            break
        time.sleep(0.05)
    else:
        pytest.fail("孙进程还活着")


def test_job_file_error_is_a_print_failure(tmp_path):
    with pytest.raises(ip.PrintFailed):
        ip.make([], tmp_path / "o.pdf", tmp_path / "没有这个目录")


def test_waiting_for_the_slot_holds_no_connection(user_a, monkeypatch):
    """别人正在排：等的时候数据库连接是还回去的；等不到就先出报销包，写明没排；位子空出来再生成就有。"""
    c = user_a.client
    set_header(c)
    uploaded(c, local_entry(c)["id"], fx.invoice_pdf(NO.format(1)), name="a.pdf")
    used = []
    real = ip.Slot.wait

    def wait(self):
        used.append(db.engine().pool.checkedout())
        real(self)

    monkeypatch.setattr(ip.Slot, "wait", wait)
    monkeypatch.setattr(ip, "SLOT_WAIT", 0.05)
    with ip.Slot() as other:
        assert other.ready()
        s = generated(c)
    assert used == [0]
    assert (s["version"], s["totals"]["print"]) == (
        1,
        {"failed": True, "reason": "别人也在生成，等了 0.05 秒没轮到"},
    )
    s = generated(c)
    assert (s["version"], s["totals"]["print"]["pages"]) == (2, 1)
    assert not ip._ONE.locked()


def test_print_publish_failure_leaves_no_file(user_a, monkeypatch, files_dir):
    """PDF 已经改名到正式位置、目录却没落盘：不留孤儿文件，报销包照常生成。"""
    c = user_a.client
    set_header(c)
    uploaded(c, local_entry(c)["id"], fx.invoice_pdf(NO.format(1)), name="a.pdf")
    before = set(files_dir.rglob("*.pdf"))
    real = storage.DiskStorage.put

    def put(self, key, src):
        real(self, key, src)
        if key.endswith(".pdf"):
            raise OSError("fsync")

    monkeypatch.setattr(storage.DiskStorage, "put", put)
    s = generated(c)
    assert s["totals"]["print"] == {"failed": True, "reason": ""}
    assert set(files_dir.rglob("*.pdf")) == before and not list((files_dir / "tmp").iterdir())
    assert not [n for n in unzip(download(c, s["id"]).content) if "打印版" in n]


@pytest.mark.skipif(not os.path.exists("/proc/self/oom_score_adj"), reason="只有 Linux 有")
def test_child_limits_itself():
    code = (
        "import resource as r; from app.export import invoice_print as ip; ip._guard();"
        "print(r.getrlimit(r.RLIMIT_DATA)[0], open('/proc/self/oom_score_adj').read().strip());"
        "bytearray(ip.CHILD_DATA)"
    )
    r = subprocess.run([ip.sys.executable, "-c", code], capture_output=True, text=True)
    assert r.stdout.split() == [str(ip.CHILD_DATA), "1000"]
    assert r.returncode != 0 and "MemoryError" in r.stderr
