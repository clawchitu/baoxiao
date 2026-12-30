"""发票打印版 PDF（PR-Y，黄总 12/29「后面能直接帮排版成这样吗」「截图就单独排」）。

当月发票按 A4 横向一页四张（2×2）排好，顺序和 `发票/` 里的编号一样（也就是报销单的行序）；付款截图等其他凭证、
导航截图接在后面单独成页，一页多张，不和发票混排。每张上方有一行小字：编号、地区或客户、日期、摘要。

- 一律等比缩放、居中，不裁、不变形，纸边留 8 毫米。
- PDF 发票整页矢量嵌入（字和二维码不变糊），每一页都排；电子签章常是「签名」批注，先并进页面再嵌，不然章会丢。
- 转正：PDF 按 /Rotate，照片按 EXIF；发票再看二维码的朝向（票上的二维码总是正着印的，横竖的纸都看）。
  竖着的页面（A4 竖版发票、行程单）放进四分之一格会缩到三成，所以占左半页或右半页。
- OFD、打不开的文件：原位置放一个框，写明是哪一笔、哪个文件、为什么，同时在结果里列出来给页面显示。

内存：容器上限 256 MB，所以在子进程里跑（`make` → `python -m app.export.invoice_print`），一页存一个文件，最后按引用
拼起来，不把整本放在内存里；坏文件最多弄坏子进程。子进程整个失败时抛 PrintFailed，报销包照常生成，由调用方写明。
"""

from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import re
import resource
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

INVOICE, OTHER, NAV = "invoice", "other", "nav"

MB = 1024 * 1024
TIMEOUT = 120
SLOT_WAIT = 30
# 容器一共 256 MB，服务自己常驻约 85 MB。私有内存（RLIMIT_DATA，Linux 上堆和匿名映射都算）各限一个数，
# 超了申请不到内存，按「这一张排不进来」处理；真撞到容器上限时，内核先杀 oom_score_adj 高的，也就是这里，不是服务
CHILD_DATA = 140 * MB
RENDER_DATA = 80 * MB
CHILD_FSIZE = 200 * MB
RENDER_TIMEOUT = 10
TURN_SECONDS = 45  # 看 PDF 页朝向一共最多花这么久，超了后面的按原样放（文件不会少），结果里写明几页没看

PAGE_W, PAGE_H = 841.89, 595.28  # A4 横向，单位磅
MARGIN = 22.7  # 8 毫米：一般打印机印得到
GAP = 11.3  # 格子之间 4 毫米
LABEL_H = 11  # 每格上方标注的高度
LABEL_SIZE = 7.5
PDF_PAGES_MAX = 2000  # 一份里 PDF 总共最多排这么多页，再多写明
PIXELS_MAX = 50_000_000  # JPEG 能边解边缩，放宽到这么大
PIXELS_FULL = 12_500_000  # 只能整张解开的（PNG、渐进式 JPEG），也是原样嵌进去的上限（手机预览单张最多 1600 万）
PIXELS_KEEP = 6_000_000  # 要重新压的图超过这么大就缩一半
PIXELS_PREVIEW = 16_000_000  # PDF 里单张图超过它，手机预览（web/src/lib/pdf.ts 的 MAX_IMAGE_PIXELS）会跳过不画
PIXELS_PAGE = 8_000_000  # 上面那种页改成画好的一张图，最多这么多像素（A4 约 290 dpi）
TALL = 1.2  # 高 / 宽超过它算竖版

FONTS = (  # 标注用的中文字体（嵌进 PDF）；都没有时退回 PDF 阅读器自带的宋体
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
)


@dataclass(frozen=True)
class PrintItem:
    group: str  # invoice / other / nav
    path: str  # 本机文件
    ext: str
    name: str  # zip 里的路径
    no: str  # 这个文件夹里的编号，「03」
    label: str  # 「南京 2026-12-09 客户餐」


class PrintFailed(Exception):
    """整份没排出来。`reason` 是给人看的原因，说不清的留空。"""

    def __init__(self, detail: str, reason: str = "") -> None:
        super().__init__(detail)
        self.reason = reason


_ONE = threading.Lock()  # 同一时刻只排一份：几个人同时生成时，子进程的内存不叠在一起


class Slot:
    """排版的位子（`_ONE`）。要等的时候不能占着数据库连接（一共 5 条）：`ready()` 不等；拿不到时调用方先把事务退掉，
    再 `wait()`，最多等 SLOT_WAIT 秒；还等不到就算了（`gave_up`），这一版不带打印版。用 with，出来就让位。"""

    def __init__(self) -> None:
        self.held = self.gave_up = False

    def ready(self) -> bool:
        self.held = self.held or _ONE.acquire(blocking=False)
        return self.held

    def wait(self) -> None:
        self.held = self.held or _ONE.acquire(timeout=SLOT_WAIT)
        self.gave_up = not self.held

    def __enter__(self) -> Slot:
        return self

    def __exit__(self, *_) -> None:
        if self.held:
            self.held = False
            _ONE.release()


def _tail(path: Path, n: int = 800) -> str:
    with open(path, "rb") as f:
        f.seek(max(0, path.stat().st_size - n))
        return f.read().decode("utf-8", "replace")


def make(items: Sequence[PrintItem], out: Path, workdir: Path) -> dict:
    """排好写到 `out`，返回 {"pages": 页数, "skipped": [{"name", "label", "reason"}]}，
    有没来得及看朝向的页时多一个 "unchecked": 几页。整个失败抛 PrintFailed。

    调用方先占好 `Slot`。子进程自成一个进程组，超时、出错都整组杀掉（里面可能正跑着 pdftoppm）。"""
    try:
        with tempfile.TemporaryDirectory(dir=workdir) as d:
            job, result, err = Path(d) / "job.json", Path(d) / "result.json", Path(d) / "err.txt"
            job.write_text(json.dumps([asdict(x) for x in items], ensure_ascii=False), encoding="utf-8")
            with open(err, "wb") as e:
                p = subprocess.Popen(
                    [sys.executable, "-m", "app.export.invoice_print", str(job), str(out), str(result), d],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=e,
                    cwd=Path(__file__).resolve().parents[2],
                    start_new_session=True,
                )
            try:
                code = p.wait(TIMEOUT)
            finally:
                with contextlib.suppress(OSError):  # 组里已经没有进程了
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            if code != 0:
                raise PrintFailed(f"exit {code}: {_tail(err)}")
            return json.loads(result.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired as e:
        raise PrintFailed(repr(e)[:400], f"附件太多或者太大，{TIMEOUT} 秒没排完") from None
    except (OSError, ValueError) as e:
        raise PrintFailed(repr(e)[:400]) from None


# ---------------------------------------------------------------------------
# 下面在子进程里跑


class _Bad(Exception):
    """这个附件排不进来，内容是给人看的原因。"""


@dataclass
class _Piece:
    """一格里放的东西：照片、PDF 的一页，或者一句「没排进来」。`w`、`h` 是转正之后的宽高。"""

    item: PrintItem
    kind: str  # image / pdf / bad
    w: float = 3
    h: float = 2
    turn: int = 0  # 还要顺时针转多少度才正
    page: int = 0
    note: str = ""  # 「第 2 页」或排不进来的原因
    data: str = ""  # 图片文件（可能是转过格式的临时文件）


@dataclass(frozen=True)
class _Box:
    x: float
    y: float
    w: float
    h: float


def _qr_turn(img) -> int | None:
    """灰度图里二维码的朝向 → 顺时针转多少度才正；没有二维码（或几个朝向不一样）返回 None。"""
    import zxingcpp

    try:
        codes = zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.QRCode)
    except Exception:  # noqa: BLE001 —— 认不出就不转
        return None
    turns = {round(c.rotation / 90) * 90 % 360 for c in codes}
    return (-turns.pop()) % 360 if len(turns) == 1 else None


def _on_white(im):
    """转成 RGB，透明的地方垫白。"""
    from PIL import Image

    if im.mode not in ("RGBA", "LA", "PA", "P"):
        return im.convert("RGB")
    im = im.convert("RGBA")
    white = Image.new("RGB", im.size, "white")
    white.paste(im, mask=im.getchannel("A"))
    return white


def _rgb(im):
    """重新压之前的样子：RGB、不透明。大图缩一半，一条一条地转，不把整张图复制好几份。"""
    from PIL import Image

    if im.width * im.height <= PIXELS_KEEP:
        return _on_white(im)
    out = Image.new("RGB", ((im.width + 1) // 2, (im.height + 1) // 2))
    for y in range(0, im.height, 512):
        out.paste(_on_white(im.crop((0, y, im.width, min(y + 512, im.height)))).reduce(2), (0, y // 2))
    return out


def _image_piece(it: PrintItem, tmp: Path) -> _Piece:
    from PIL import Image

    try:
        with Image.open(it.path) as im:
            w, h = im.size
            jpeg = im.format in ("JPEG", "MPO")
            if w * h > (PIXELS_MAX if jpeg and not im.info.get("progressive") else PIXELS_FULL):
                raise _Bad("图片太大")
            exif = im.getexif().get(0x0112, 1)
            turn = {1: 0, 3: 180, 6: 90, 8: 270}.get(exif)
            if im.format == "JPEG" and im.mode in ("L", "RGB") and turn is not None and w * h <= PIXELS_FULL:
                # JPEG 原样嵌进去，不重新压；这里整张解一遍（只要灰度），坏的、半截的在这一步就发现
                data = it.path
                im.draft("L", im.size)
                gray = im.convert("L")
            else:
                if jpeg:
                    k = next(k for k in (1, 2, 4) if w * h <= PIXELS_FULL * k * k)
                    im.draft(im.mode, (w // k, h // k))
                T = Image.Transpose
                flip = {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE,
                        6: T.ROTATE_270, 7: T.TRANSVERSE, 8: T.ROTATE_90}.get(exif)  # fmt: skip
                rgb = _rgb(im)
                rgb = rgb if flip is None else rgb.transpose(flip)
                turn, data = 0, str(tmp)
                rgb.save(tmp, "JPEG", quality=92)
                gray = rgb.convert("L")
                w, h = rgb.size
            if it.group == INVOICE:
                qr = _qr_turn(gray)  # 按没转过的像素量的，比 EXIF 可信（EXIF 可能是乱写的）
                turn = turn if qr is None else qr
    except _Bad:
        raise
    except MemoryError:
        raise _Bad("图片太大") from None
    except Exception:  # noqa: BLE001 —— 坏图什么错都可能抛
        raise _Bad("图片打不开，可能传坏了") from None
    if turn % 180:
        w, h = h, w
    return _Piece(it, "image", w, h, turn, data=data)


def _open_pdf(path: str):
    import pikepdf

    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError:
        raise _Bad("PDF 有密码") from None
    except Exception:  # noqa: BLE001
        raise _Bad("PDF 打不开，可能传坏了") from None
    return pdf


def _page_size(page) -> tuple[float, float]:
    x0, y0, x1, y1 = (float(v) for v in page.cropbox)
    w, h = abs(x1 - x0), abs(y1 - y0)
    if w < 1 or h < 1:
        raise ValueError("空白页面")
    return (h, w) if int(page.obj.get("/Rotate", 0)) % 180 else (w, h)


# 不往里走的：指回上级的、不会画出来的
NOT_DRAWN = {"/Parent", "/P", "/A", "/AA", "/Dest", "/Popup", "/Metadata", "/ToUnicode", "/CIDSet", "/CIDToGIDMap",
             "/FontFile", "/FontFile2", "/FontFile3"}  # fmt: skip
INLINE = re.compile(rb"\bBI\b(.{0,600}?)\bID\b", re.S)


def _biggest_image(page) -> int:
    """画这一页会用到的最大一张图有多少像素。从页面内容、资源、批注出发，凡是够得着的都看：普通图片、表单和
    底纹里的、批注外观里的（嵌进去之前会并进页面）、直接写在内容流里的内联图。"""
    import pikepdf

    best, seen = 0, set()
    todo = [page.obj.get("/Contents"), page.resources, page.obj.get("/Annots")]
    while todo:
        x = todo.pop()
        if not isinstance(x, pikepdf.Object) or (x.is_indirect and x.objgen in seen):
            continue
        if x.is_indirect:
            seen.add(x.objgen)
        try:
            if isinstance(x, pikepdf.Array):
                todo.extend(x)
                continue
            if not isinstance(x, (pikepdf.Dictionary, pikepdf.Stream)):
                continue
            # 资源表里的名字是随便起的（底纹也可以叫 /P），只有正经对象才按键名跳过
            real = any(k in x for k in ("/Type", "/Subtype", "/Rect"))
            todo.extend(v for k, v in x.items() if not (real and k in NOT_DRAWN))
            if not isinstance(x, pikepdf.Stream):
                continue
            if x.get("/Subtype") == "/Image":
                best = max(best, int(x.get("/Width", 0)) * int(x.get("/Height", 0)))
                continue
            for m in INLINE.finditer(x.read_bytes()):
                side = [re.search(rb"/%b\s+(\d+)" % k, m[1]) for k in (rb"W(?:idth)?", rb"H(?:eight)?")]
                if all(side):
                    best = max(best, int(side[0][1]) * int(side[1][1]))
        except MemoryError:
            return PIXELS_MAX * 100  # 解开都装不下：当成大图
        except Exception:  # noqa: BLE001 —— 写得不规矩的对象跳过，不因为它判整个 PDF 打不开
            continue
    return best


def _page_image(path: str, page: int, w: float, h: float, dst: Path) -> None:
    """把一页 PDF 画成 JPEG（带批注里的章，按 /Rotate 转好）。"""
    dpi = min(300, int((PIXELS_PAGE / (w * h)) ** 0.5 * 72))
    n = str(page + 1)
    try:
        subprocess.run(
            ["pdftoppm", "-jpeg", "-jpegopt", "quality=90", "-cropbox", "-r", str(dpi), "-f", n, "-l", n, "-singlefile",
             path, str(dst.with_suffix(""))],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=RENDER_TIMEOUT * 3, check=True, preexec_fn=lambda: _limit(resource.RLIMIT_DATA, RENDER_DATA),
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        raise _Bad("里面的图片太大") from None


def _limit(what: int, v: int) -> None:
    with contextlib.suppress(ValueError, OSError):  # macOS 有的不支持
        resource.setrlimit(what, (v, v))


def _pdf_turn(path: str, page: int, tmp: Path) -> int:
    """把一页 PDF 画成灰度图看二维码朝向：扫描件横着、倒着放的，PDF 自己不说，纸是横的竖的都可能。"""
    from PIL import Image

    out = tmp.with_suffix("")
    n = str(page + 1)
    try:
        subprocess.run(
            ["pdftoppm", "-gray", "-r", "110", "-f", n, "-l", n, "-singlefile", path, str(out)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=RENDER_TIMEOUT, check=True, preexec_fn=lambda: _limit(resource.RLIMIT_DATA, RENDER_DATA),
        )  # fmt: skip
        with Image.open(out.with_suffix(".pgm")) as im:
            return _qr_turn(im.convert("L")) or 0
    except Exception:  # noqa: BLE001 —— 画不出来就按原样放
        return 0
    finally:
        out.with_suffix(".pgm").unlink(missing_ok=True)


@dataclass
class _Budget:
    """整份任务里 PDF 还能排几页、看朝向到几点为止。"""

    pages: int
    turn_until: float
    unchecked: int = 0  # 没来得及看朝向的发票页


def _pdf_page(pdf, it: PrintItem, i: int, note: str, tmp: Path, left: _Budget) -> _Piece:
    w, h = _page_size(pdf.pages[i])
    p = _Piece(it, "pdf", w, h, page=i, note=note)
    if it.group == INVOICE and time.monotonic() >= left.turn_until:
        left.unchecked += 1
    elif it.group == INVOICE:
        p.turn = _pdf_turn(it.path, i, tmp)
        if p.turn % 180:
            p.w, p.h = h, w
    if _biggest_image(pdf.pages[i]) > PIXELS_PREVIEW:
        p.kind, p.data = "image", str(tmp.with_name(f"{tmp.stem}-{i}.jpg"))
        _page_image(it.path, i, w, h, Path(p.data))
    return p


def _pdf_pieces(it: PrintItem, tmp: Path, left: _Budget) -> list[_Piece]:
    out = []
    with _open_pdf(it.path) as pdf:
        try:
            n = len(pdf.pages)
        except Exception:  # noqa: BLE001
            raise _Bad("PDF 打不开，可能传坏了") from None
        if not n:
            raise _Bad("PDF 里没有页面")
        fits = min(n, left.pages)
        for i in range(fits):
            note = f"第 {i + 1}/{n} 页" if n > 1 else ""
            try:
                out.append(_pdf_page(pdf, it, i, note, tmp, left))
            except Exception as e:  # noqa: BLE001 —— 一页有问题只写明这一页，别的页照排
                why = str(e) if isinstance(e, _Bad) else "PDF 打不开，可能传坏了"
                out.append(_Piece(it, "bad", note=f"{note} {why}".strip()))
    left.pages -= fits
    if n > fits:
        why = f"PDF 有 {n} 页，只排了前 {fits} 页" if fits else "附件的总页数太多，排不下了"
        out.append(_Piece(it, "bad", note=why))
    return out


def pieces_of(it: PrintItem, tmp: Path, left: _Budget) -> list[_Piece]:
    try:
        if it.ext == "ofd":
            raise _Bad("OFD 格式排不进来")
        return _pdf_pieces(it, tmp, left) if it.ext == "pdf" else [_image_piece(it, tmp)]
    except _Bad as e:
        return [_Piece(it, "bad", note=str(e))]


def _grid(cols: int, rows: int) -> list[_Box]:
    """一页分成 cols × rows 格，先左后右、先上后下。"""
    w = (PAGE_W - 2 * MARGIN - GAP * (cols - 1)) / cols
    h = (PAGE_H - 2 * MARGIN - GAP * (rows - 1)) / rows
    return [
        _Box(MARGIN + c * (w + GAP), PAGE_H - MARGIN - h - r * (h + GAP), w, h)
        for r in range(rows)
        for c in range(cols)
    ]


Placed = list[tuple[_Box, _Piece]]


def layout_invoices(pieces: Sequence[_Piece]) -> list[Placed]:
    """横的占四分之一页，竖的占左半页或右半页；按顺序放，这一页放不下就换页（不往回填）。"""
    quarter, half = _grid(2, 2), _grid(2, 1)
    pages: list[Placed] = []
    free: list[int] = []  # 这一页还空着的四分之一格：0 左上、1 右上、2 左下、3 右下
    for p in pieces:
        if p.kind != "bad" and p.h > p.w * TALL:
            side = next((s for s in (0, 1) if s in free and s + 2 in free), None)
            if side is None:
                pages.append([])
                free, side = [0, 1, 2, 3], 0
            free = [x for x in free if x not in (side, side + 2)]
            pages[-1].append((half[side], p))
        else:
            if not free:
                pages.append([])
                free = [0, 1, 2, 3]
            pages[-1].append((quarter[free.pop(0)], p))
    return pages


def layout_others(pieces: Sequence[_Piece]) -> list[Placed]:
    """截图按高矮分开排，免得长截图被挤小：手机长截图一页 4 张（和手机上差不多大），竖版照片 3 张、
    竖版文件 2 张、横的 2×2。同一类里保持原来的顺序。"""
    grids = {"long": _grid(4, 1), "photo": _grid(3, 1), "doc": _grid(2, 1), "wide": _grid(2, 2)}
    groups: dict[str, list[_Piece]] = {}
    for p in pieces:
        ratio = p.h / p.w
        if p.kind == "bad" or ratio <= 1:
            k = "wide"
        elif p.item.ext == "pdf":
            k = "doc"
        else:
            k = "long" if ratio >= 1.6 else "photo"
        groups.setdefault(k, []).append(p)
    pages = []
    for k, ps in groups.items():
        n = len(grids[k])
        pages.extend(list(zip(grids[k], ps[i : i + n], strict=False)) for i in range(0, len(ps), n))
    return pages


def fit(box: _Box, w: float, h: float) -> _Box:
    """宽高 w × h 的东西等比缩放、放在格子（去掉标注那一行）正中。"""
    room = box.h - LABEL_H
    k = min(box.w / w, room / h)
    return _Box(box.x + (box.w - w * k) / 2, box.y + (room - h * k) / 2, w * k, h * k)


def _font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    for path, index in FONTS:
        if Path(path).exists():
            pdfmetrics.registerFont(TTFont("label", path, subfontIndex=index))
            return "label"
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _cut(text: str, font: str, size: float, width: float) -> str:
    from reportlab.pdfbase.pdfmetrics import stringWidth

    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


KIND = {INVOICE: "发票", OTHER: "凭证", NAV: "导航"}


def _embed_jpeg(pdf, r: _Box, p: _Piece) -> None:
    """JPEG 文件原样放进 PDF（不解码、不重新压），按 `turn` 转正。不用 reportlab 画图：它把每张图解开留在内存里，
    60 张照片要 600 多 MB。"""
    import pikepdf
    from PIL import Image

    with Image.open(p.data) as im:
        size, space = im.size, "/DeviceGray" if im.mode == "L" else "/DeviceRGB"
    obj = pdf.make_stream(
        Path(p.data).read_bytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=size[0], Height=size[1],
        ColorSpace=pikepdf.Name(space), BitsPerComponent=8, Filter=pikepdf.Name.DCTDecode,
    )  # fmt: skip
    page = pdf.pages[0]
    name = page.add_resource(obj, pikepdf.Name.XObject)
    # 图片占单位正方形：放大、转 turn 度（顺时针）、移到位置上
    a, b, c, d, e, f = {
        0: (r.w, 0, 0, r.h, r.x, r.y),
        90: (0, -r.h, r.w, 0, r.x, r.y + r.h),
        180: (-r.w, 0, 0, -r.h, r.x + r.w, r.y + r.h),
        270: (0, r.h, -r.w, 0, r.x + r.w, r.y),
    }[p.turn]
    cm = " ".join(f"{v:.3f}" for v in (a, b, c, d, e, f))
    page.contents_add(f"q {cm} cm {name} Do Q".encode())


def _draw_page(placed: Placed, font: str, dst: Path, opened: dict) -> None:
    """一页：标注和「没排进来」的框用 reportlab 画，照片和 PDF 页再放上去。

    `opened`：上一页留下来的、还开着的 PDF（路径 → 文件）：几百页的 PDF 不用每页重开一遍；这一页没用到的关掉。"""
    import pikepdf
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen.canvas import Canvas

    base = io.BytesIO()
    c = Canvas(base, pagesize=(PAGE_W, PAGE_H), pageCompression=1)
    for box, p in placed:
        it = p.item
        c.setFillGray(0.35)
        c.setFont(font, LABEL_SIZE)
        label = " ".join(x for x in (f"{KIND[it.group]} {it.no}", it.label, p.note if p.kind != "bad" else "") if x)
        c.drawString(box.x, box.y + box.h - LABEL_SIZE, _cut(label, font, LABEL_SIZE, box.w))
        if p.kind == "bad":
            c.setStrokeGray(0.5)
            c.rect(box.x, box.y, box.w, box.h - LABEL_H)
            c.setFillGray(0)
            y = box.y + box.h - LABEL_H - 34
            for size, text in (
                (15, "这一张没排进来，请单独打印"),
                (11, it.label),
                (11, f"原因：{p.note}"),
                (11, f"文件：{it.name}"),
            ):
                c.setFont(font, size)
                for line in simpleSplit(text, font, size, box.w - 28)[:4]:
                    c.drawString(box.x + 14, y, line)
                    y -= size * 1.5
                y -= 5
    c.showPage()
    c.save()
    base.seek(0)
    with pikepdf.open(base) as page_pdf:
        _close(opened, keep={p.item.path for _, p in placed if p.kind == "pdf"})
        for box, p in placed:
            if p.kind == "image":
                _embed_jpeg(page_pdf, fit(box, p.w, p.h), p)
            if p.kind != "pdf":
                continue
            src = opened.get(p.item.path)
            if src is None:
                src = opened[p.item.path] = _open_pdf(p.item.path)
                src.flatten_annotations("all")
            page = src.pages[p.page]
            page.trimbox = page.cropbox  # 嵌入时按 TrimBox 裁：和阅读器看到的（CropBox）对齐
            turned = page.obj.get("/Rotate", 0)
            if p.turn:
                page.rotate(p.turn, relative=True)
            r = fit(box, p.w, p.h)
            page_pdf.pages[0].add_overlay(page, pikepdf.Rectangle(r.x, r.y, r.x + r.w, r.y + r.h))
            page.obj.Rotate = turned  # 文件还要接着用：这一页万一重画，不能转两次
        page_pdf.save(dst)


def _close(opened: dict, keep: set[str] = frozenset()) -> None:
    for path in [x for x in opened if x not in keep]:
        opened.pop(path).close()


def _render_pages(pages: list[Placed], font: str, tmp: Path) -> list[Path]:
    """逐页画。哪个 PDF 页看着能打开、真嵌的时候却出错，就把它换成「没排进来」重画这一页。"""
    out = []
    opened: dict = {}
    for i, placed in enumerate(pages):
        dst = tmp / f"p{i:04d}.pdf"
        try:
            _draw_page(placed, font, dst, opened)
        except Exception:  # noqa: BLE001
            _close(opened)
            for _, p in placed:  # 一张一张试，找出是哪张
                if p.kind == "bad":
                    continue
                try:
                    _draw_page([(_grid(1, 1)[0], p)], font, dst, opened)
                except Exception:  # noqa: BLE001
                    _close(opened)
                    p.kind, p.note = "bad", f"{p.note} 文件内容有问题，排版时出错".strip()
            _draw_page(placed, font, dst, opened)
        out.append(dst)
        gc.collect()  # reportlab 的画布互相引用，不主动收会攒着
    _close(opened)
    return out


def build(items: Sequence[PrintItem], out: Path, tmp: Path) -> dict:
    import pikepdf

    pieces: dict[str, list[_Piece]] = {INVOICE: [], OTHER: [], NAV: []}
    left = _Budget(PDF_PAGES_MAX, time.monotonic() + TURN_SECONDS)
    for i, it in enumerate(items):
        pieces[it.group].extend(pieces_of(it, tmp / f"i{i:04d}.jpg", left))
    pages = layout_invoices(pieces[INVOICE]) + layout_others(pieces[OTHER]) + layout_others(pieces[NAV])
    files = _render_pages(pages, _font(), tmp)
    with pikepdf.new() as pdf:
        for f in files:
            with pikepdf.open(f) as one:
                pdf.pages.extend(one.pages)
        pdf.save(out, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    skipped = [
        {"name": p.item.name, "label": p.item.label, "reason": p.note}
        for g in (INVOICE, OTHER, NAV)
        for p in pieces[g]
        if p.kind == "bad"
    ]
    info = {"pages": len(pages), "skipped": skipped}
    return {**info, "unchecked": left.unchecked} if left.unchecked else info


def _guard() -> None:
    """子进程自己先套上限额。不用 preexec_fn：服务是多线程的，fork 之后、exec 之前跑 Python 代码可能卡死。"""
    _limit(resource.RLIMIT_DATA, CHILD_DATA)
    _limit(resource.RLIMIT_FSIZE, CHILD_FSIZE)
    with contextlib.suppress(OSError):  # 只有 Linux 有；往高里调不用特权，pdftoppm 会继承
        Path("/proc/self/oom_score_adj").write_text("1000")


def main(argv: list[str]) -> None:
    _guard()
    job, out, result, tmp = argv
    items = [PrintItem(**x) for x in json.loads(Path(job).read_text(encoding="utf-8"))]
    Path(result).write_text(json.dumps(build(items, Path(out), Path(tmp)), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
