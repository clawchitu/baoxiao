"""报销包 zip（design.md 第 6 节；plan.md D3、Q3、内存账）。

zip 里：
    科希家报销单_YYYY-MM.xlsx（多张时 _2、_3 …）
    车补报销单_YYYY-MM.docx            （有车补才有）
    发票/NN_<地区或客户>_<日期>_<本笔第几张>.<扩展名>
    其他凭证/NN_<地区或客户>_<日期>_<本笔第几张>.<扩展名>
    导航截图/NN_<起点>-<终点>_<日期>.<扩展名>

- 文件名按 D3（取原版手机版）：NN 在每个文件夹里各自从 01 起；「本笔第几张」是这一笔记账的附件里的第几张
  （发票和其他凭证一起数，和原版手机版一样）；日期是记账日期 `YYYY-MM-DD`；`\\/:*?"<>|` 换成 `_`
  （控制字符也换掉）。导航截图的日期是车补开始日。
- 记账按（日期、建立时间、id）排，同一笔里的附件按（建立时间、id）排；车补按（开始日、建立时间、id）排。
- 一律「只存储不压缩」（ZIP_STORED）：图片和 PDF 本来就压过，xlsx、docx 本身也是 zip。
- 边读边写到磁盘上的文件（`dst`），附件一个一个从存储里流式拷进去，不在内存里拼包（plan.md 内存账）。
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

INVOICE_DIR = "发票"
OTHER_DIR = "其他凭证"
NAV_DIR = "导航截图"
COPY_CHUNK = 1024 * 1024

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
# zip 里单个文件名（不含文件夹）最多 200 字节：Linux、安卓的 ext4 / f2fs 单个文件名上限 255 字节，
# 起点、终点各 50 个汉字时导航截图的名字会超（PR #8 Opus 建议 5），超了就截短起点、终点。
NAME_MAX_BYTES = 200


def safe_part(s: str) -> str:
    """文件名里的一段：`\\/:*?"<>|` 和控制字符换成 `_`（D3）。"""
    return _BAD_CHARS.sub("_", (s or "").strip())


def zip_name(month: str) -> str:
    return f"报销包_{month}.zip"


def docx_name(month: str) -> str:
    return f"车补报销单_{month}.docx"


@dataclass(frozen=True)
class PackFile:
    """要放进 zip 的一个附件：`arcname` 是 zip 里的路径，`key` 是存储位置。"""

    arcname: str
    key: str
    attachment_id: str
    sha256: str


@dataclass(frozen=True)
class EntryFiles:
    """一笔记账和它的附件（已排好序）。`label` 是地区（出差）或客户（本地）。"""

    label: str
    date: dt.date
    files: tuple[tuple[str, str, str, str, str], ...]  # (附件 id, kind, ext, key, sha256)


@dataclass(frozen=True)
class CarFiles:
    origin: str
    destination: str
    start_date: dt.date
    files: tuple[tuple[str, str, str, str], ...]  # (附件 id, ext, key, sha256)


def attachment_layout(entries: Iterable[EntryFiles], cars: Iterable[CarFiles]) -> list[PackFile]:
    """按 D3 给每个附件起 zip 里的名字。`entries`、`cars` 由调用方按顺序给。"""
    out: list[PackFile] = []
    n = {INVOICE_DIR: 0, OTHER_DIR: 0, NAV_DIR: 0}
    for e in entries:
        label = safe_part(e.label)
        for j, (aid, kind, ext, key, sha) in enumerate(e.files, start=1):
            folder = OTHER_DIR if kind == "other" else INVOICE_DIR
            n[folder] += 1
            name = f"{n[folder]:02d}_{label}_{e.date.isoformat()}_{j}.{ext}"
            out.append(PackFile(f"{folder}/{name}", key, aid, sha))
    for c in cars:
        for aid, ext, key, sha in c.files:
            n[NAV_DIR] += 1
            head, tail = f"{n[NAV_DIR]:02d}_", f"_{c.start_date.isoformat()}.{ext}"
            route = _route(c.origin, c.destination, NAME_MAX_BYTES - _nbytes(head + tail))
            out.append(PackFile(f"{NAV_DIR}/{head}{route}{tail}", key, aid, sha))
    return out


def _nbytes(s: str) -> int:
    return len(s.encode("utf-8"))


def _cut(s: str, max_bytes: int) -> str:
    """按 UTF-8 字节截到不超过 `max_bytes`，不切断半个字。"""
    return s.encode("utf-8")[: max(max_bytes, 0)].decode("utf-8", errors="ignore")


def _route(origin: str, destination: str, budget: int) -> str:
    """「起点-终点」，整段不超过 `budget` 字节：超了两头各留一半，一头短的话多出来的让给另一头。"""
    o, d = safe_part(origin), safe_part(destination)
    if _nbytes(o) + 1 + _nbytes(d) <= budget:
        return f"{o}-{d}"
    half = (budget - 1) // 2
    if _nbytes(o) <= half:
        d = _cut(d, budget - 1 - _nbytes(o))
    elif _nbytes(d) <= half:
        o = _cut(o, budget - 1 - _nbytes(d))
    else:
        o = _cut(o, half)
        d = _cut(d, budget - 1 - _nbytes(o))
    return f"{o}-{d}"


def _info(name: str, when: dt.datetime) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(name, date_time=when.timetuple()[:6])
    zi.compress_type = zipfile.ZIP_STORED
    zi.external_attr = 0o644 << 16
    return zi


def write_zip(
    dst: Path,
    documents: Iterable[tuple[str, Path]],
    files: Iterable[PackFile],
    open_file: Callable[[str], Path],
    when: dt.datetime,
) -> None:
    """写报销包到 `dst`。`documents`：(zip 里的名字, 本机文件)——报销单和车补单；`files`：附件；
    `open_file(key)` 给出附件在本机的路径（找不到抛 FileNotFoundError）。全部流式拷贝，每次最多 1 MB。"""
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for name, path in documents:
            _copy_in(zf, name, path, when)
        for f in files:
            _copy_in(zf, f.arcname, open_file(f.key), when)


def _copy_in(zf: zipfile.ZipFile, name: str, path: Path, when: dt.datetime) -> None:
    zi = _info(name, when)
    zi.file_size = path.stat().st_size
    with open(path, "rb") as src, zf.open(zi, "w", force_zip64=zi.file_size > 0x7FFFFFFF) as out:
        shutil.copyfileobj(src, out, COPY_CHUNK)
