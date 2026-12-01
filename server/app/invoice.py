"""电子发票（PDF、OFD）识别：读文字层填表，PDF 再用二维码核对（黄总 12/1 反馈，PR-G）。

不用 AI、不调云接口，全在本机：
- PDF：`pdftotext -layout`（poppler）读前 2 页文字；`pdfimages` 抽第 1 页的图，zxing-cpp 认二维码。
  子进程都有超时（10 秒），同时最多 2 个识别在跑（容器 256 MB，子进程也算在里面）。
- OFD：ZIP 包，读 `Doc_*/Pages/Page_*/Content.xml` 里的 TextCode；解压总量有上限（防 ZIP 炸弹），
  带 DOCTYPE / ENTITY 的 XML 直接不读（不展开实体）。
- 认不出就返回空结果，不报错：用户照常手填。

字段：发票号码、开票日期、价税合计（小写）、项目名称（`*生产生活服务*住宿费` 取最后一段）→ 类别。
二维码内容 `01,32,,发票号码,金额,YYYYMMDD,,校验码`：金额可能是价税合计，也可能是不含税金额，两种都算对上。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree

from .storage.sniff import is_ofd, zip_dir_ok

TIMEOUT = 10
TEXT_MAX = 1024 * 1024  # 文字层最多读 1 MB
IMAGE_MAX = 4 * 1024 * 1024  # 抽出来的单张图超过 4 MB 不认（发票二维码只有几十 KB）
IMAGE_PIXELS_MAX = 4_000_000  # pdfimages -list 里有比这大的图就不抽（PR #11 Opus 建议 1）
IMAGE_COUNT_MAX = 50
CHILD_AS = 256 * 1024 * 1024  # 子进程地址空间上限
CHILD_FSIZE = 16 * 1024 * 1024  # 子进程单个输出文件上限
OFD_TOTAL_MAX = 20 * 1024 * 1024  # OFD 解压后总量上限
OFD_PAGE_MAX = 2 * 1024 * 1024  # 单页 Content.xml 上限
_slots = threading.BoundedSemaphore(2)

# 类别：按项目名称最后一段里的关键字，先匹配先得；都不像就留空让用户选
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("amt_lodging", ("住宿",)),
    ("amt_entertain", ("餐饮",)),
    ("amt_transport", ("运输", "客运", "机票", "火车", "通行费", "车票", "航空")),
    ("amt_office", ("办公", "文具", "纸制品", "耗材", "印刷")),
]


@dataclass
class Parsed:
    invoice_no: str | None = None
    date: str | None = None  # YYYY-MM-DD
    amount: str | None = None  # 价税合计（小写），两位小数
    item: str | None = None  # 项目名称最后一段，如「住宿费」
    category: str | None = None  # amt_transport / amt_lodging / amt_entertain / amt_office
    check: str = "none"  # ok：二维码和文字对上；mismatch：有对不上的；none：没有二维码可核对
    mismatch: list[str] = field(default_factory=list)  # invoice_no / amount / date

    def json(self) -> dict:
        return asdict(self)


def category_of(item: str | None) -> str | None:
    if not item:
        return None
    for f, words in CATEGORY_RULES:
        if any(w in item for w in words):
            return f
    return None


def _money(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _date(y: str, m: str, d: str) -> str | None:
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


_NO = re.compile(r"发票号码\s*[:：]?\s*(\d{8,20})")
_DATE = re.compile(r"开票日期\s*[:：]?\s*(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})")
_TOTAL = re.compile(r"[（(]\s*小\s*写\s*[)）]\s*[¥￥]?\s*(\d[\d,]*\.\d{1,2})")
_ITEM = re.compile(r"\*[^*\s]+\*([^\s*]+)")
_SUBTOTAL = re.compile(r"(?<!税)合\s*计\s*[¥￥]\s*(\d[\d,]*\.\d{1,2})")  # 「合 计 ¥269.01 ¥16.14」的第一个


def parse_text(text: str) -> Parsed:
    p = Parsed()
    if m := _NO.search(text):
        p.invoice_no = m.group(1)
    if m := _DATE.search(text):
        p.date = _date(*m.groups())
    if (m := _TOTAL.search(text)) and (v := _money(m.group(1))) is not None:
        p.amount = str(v)
    if m := _ITEM.search(text):
        p.item = m.group(1)
        p.category = category_of(p.item)
    return p


def parse_qr(raw: str) -> dict | None:
    """`01,32,,发票号码,金额,YYYYMMDD,,校验码` → {invoice_no, amount, date}；不是这个格式返回 None。"""
    parts = raw.strip().split(",")
    if len(parts) < 6 or not parts[3].isdigit():
        return None
    d = parts[5]
    return {
        "invoice_no": parts[3],
        "amount": _money(parts[4]) if parts[4] else None,
        "date": _date(d[:4], d[4:6], d[6:8]) if len(d) == 8 and d.isdigit() else None,
    }


def cross_check(p: Parsed, qr: dict | None, text: str) -> Parsed:
    """二维码和文字层核对；文字层缺的号码、日期用二维码补。二维码金额等于价税合计或不含税金额（「合 计」那行的
    第一个 ¥ 金额）都算对上；税额等别的数不算（PR #11 Codex 建议 1）。"""
    if qr is None:
        return p
    p.check = "ok"
    if qr["invoice_no"]:
        if p.invoice_no is None:
            p.invoice_no = qr["invoice_no"]
        elif p.invoice_no != qr["invoice_no"]:
            p.mismatch.append("invoice_no")
    if qr["date"]:
        if p.date is None:
            p.date = qr["date"]
        elif p.date != qr["date"]:
            p.mismatch.append("date")
    if qr["amount"] is not None and p.amount is not None:
        ok = {Decimal(p.amount)}
        if m := _SUBTOTAL.search(text):
            ok.add(_money(m.group(1)))
        if qr["amount"] not in ok:
            p.mismatch.append("amount")
    if p.mismatch:
        p.check = "mismatch"
    return p


# ---------------------------------------------------------------------------
# PDF


def _limits(fsize: int):
    def apply() -> None:  # 子进程里、exec 之前：地址空间、写文件大小都封顶（macOS 不支持的就算了）
        for what, v in ((resource.RLIMIT_AS, CHILD_AS), (resource.RLIMIT_FSIZE, fsize)):
            try:
                resource.setrlimit(what, (v, v))
            except (ValueError, OSError):
                pass

    return apply


def _run(args: list[str], stdout: Path | None = None, fsize: int = CHILD_FSIZE) -> bool:
    """跑 poppler 的命令：超时 10 秒、限内存和输出文件大小；输出写文件（不在本进程里攒），返回是否正常结束。"""
    try:
        with open(stdout or os.devnull, "wb") as out:
            r = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=TIMEOUT,
                check=False,
                preexec_fn=_limits(fsize),  # 子进程里只调 setrlimit，不碰别的锁
            )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _read(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            return f.read(TEXT_MAX).decode("utf-8", "replace")
    except OSError:
        return ""


def pdf_text(path: Path, workdir: Path) -> str:
    with tempfile.TemporaryDirectory(dir=workdir) as d:
        out = Path(d) / "t.txt"
        # 文字超过上限时 pdftotext 会被 SIGXFSZ 停掉；前面那部分照样能用
        _run(["pdftotext", "-layout", "-enc", "UTF-8", "-l", "2", str(path), "-"], stdout=out, fsize=TEXT_MAX)
        return _read(out)


def _images_small(path: Path, d: str) -> bool:
    """`pdfimages -list` 看第 1 页：图不多、没有特别大的才抽（发票只有二维码、印章几张小图）。"""
    lst = Path(d) / "list.txt"
    if not _run(["pdfimages", "-list", "-f", "1", "-l", "1", str(path)], stdout=lst, fsize=256 * 1024):
        return False
    rows = [x.split() for x in _read(lst).splitlines()[2:] if x.strip()]
    if len(rows) > IMAGE_COUNT_MAX:
        return False
    try:
        return all(int(r[3]) * int(r[4]) <= IMAGE_PIXELS_MAX for r in rows)
    except (IndexError, ValueError):
        return False


def _gray(path: Path) -> tuple[bytes, int, int] | None:
    """pdfimages 输出的 PNM（P4/P5/P6）转成 8 位灰度。"""
    data = path.read_bytes()
    m = re.match(rb"(P[456])\s+(?:#[^\n]*\s+)*(\d+)\s+(\d+)\s+(?:(\d+)\s)?", data)
    if not m:
        return None
    kind, w, h = m.group(1), int(m.group(2)), int(m.group(3))
    if kind == b"P4":  # PBM 的 maxval 不存在，正则多吃的一组要还回去
        start = m.start(4) if m.group(4) else m.end()
    else:
        start = m.end()
    px = data[start:]
    if kind == b"P5":
        return (px[: w * h], w, h) if len(px) >= w * h else None
    if kind == b"P6":
        return (px[1 : 3 * w * h : 3], w, h) if len(px) >= 3 * w * h else None  # 取绿色通道
    row = (w + 7) // 8
    if w * h > 1_000_000 or len(px) < row * h:  # 逐像素转换慢，二维码用不着这么大
        return None
    out = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            if not (px[y * row + x // 8] >> (7 - x % 8)) & 1:  # PBM 1 = 黑
                out[y * w + x] = 255
    return bytes(out), w, h


def pdf_qr(path: Path, workdir: Path) -> str | None:
    import zxingcpp

    with tempfile.TemporaryDirectory(dir=workdir) as d:
        if not _images_small(path, d) or not _run(["pdfimages", "-f", "1", "-l", "1", str(path), f"{d}/i"]):
            return None
        for f in sorted(Path(d).glob("i-*")):
            if f.stat().st_size > IMAGE_MAX:
                continue
            g = _gray(f)
            if g is None or g[1] < 21 or g[2] < 21:
                continue
            try:
                found = zxingcpp.read_barcodes(memoryview(g[0]).cast("B", (g[2], g[1])))
            except Exception:  # noqa: BLE001 —— 认不出就算了
                continue
            for b in found:
                if parse_qr(b.text):
                    return b.text
    return None


# ---------------------------------------------------------------------------
# OFD


_PAGE = re.compile(r"^Doc_\d+/Pages/Page_\d+/Content\.xml$", re.IGNORECASE)


def ofd_text(path: Path) -> str:
    if not zip_dir_ok(path):
        return ""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if sum(i.file_size for i in infos) > OFD_TOTAL_MAX:
                return ""
            pages = sorted((i for i in infos if _PAGE.match(i.filename)), key=lambda i: i.filename)[:2]
            lines: list[str] = []
            for i in pages:
                if i.file_size > OFD_PAGE_MAX:
                    continue
                with zf.open(i) as f:
                    raw = f.read(OFD_PAGE_MAX + 1)
                if len(raw) > OFD_PAGE_MAX or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                    continue
                root = ElementTree.fromstring(raw)
                lines += [el.text or "" for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "TextCode"]
            return "\n".join(lines)
    except (zipfile.BadZipFile, OSError, ElementTree.ParseError, ValueError, RuntimeError):
        return ""


# ---------------------------------------------------------------------------
# 入口


def parse_file(path: Path, ext: str, workdir: Path, *, with_qr: bool = True, wait: bool = True) -> Parsed:
    """ext：pdf / ofd。任何意外都返回空结果（照常手填），不抛出。wait=False（上传时顺手读号码）：
    两个识别都在跑就不等，直接返回空结果，不拖慢上传。"""
    if not _slots.acquire(blocking=wait):
        return Parsed()
    try:
        if ext == "ofd":
            return parse_text(ofd_text(path))
        text = pdf_text(path, workdir)
        p = parse_text(text)
        if with_qr:
            raw = pdf_qr(path, workdir)
            p = cross_check(p, parse_qr(raw) if raw else None, text)
        return p
    except Exception:  # noqa: BLE001
        return Parsed()
    finally:
        _slots.release()


def is_ofd_limited(path: Path) -> bool:
    """上传 / 识别时认 OFD：和识别共用同时 2 个的名额（PR #11 Opus 建议 3）。"""
    with _slots:
        return is_ofd(path)


if __name__ == "__main__":  # 镜像自检：python -m app.invoice 发票.pdf
    target = Path(sys.argv[1])
    print(json.dumps(parse_file(target, target.suffix.lstrip(".").lower(), Path(tempfile.gettempdir())).json()))
