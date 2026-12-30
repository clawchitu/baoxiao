"""报销包 zip（design.md 第 6 节；plan.md D3、Q3、内存账）。

zip 里：
    科希家报销单_YYYY-MM.xlsx（多张时 _2、_3 …）
    车补报销单_YYYY-MM.docx            （有车补才有）
    发票打印版_YYYY-MM.pdf             （有附件才有，PR-Y：见 invoice_print）
    发票/NN_<地区或客户>_<日期>_<本笔第几张>.<扩展名>
    其他凭证/NN_<地区或客户>_<日期>_<本笔第几张>.<扩展名>
    导航截图/NN_<起点>-<终点>_<日期>.<扩展名>

- 文件名按 D3（取原版手机版）：NN 在每个文件夹里各自从 01 起；「本笔第几张」是这一笔记账的附件里的第几张
  （发票和其他凭证一起数，和原版手机版一样）；日期是记账日期 `YYYY-MM-DD`；`\\/:*?"<>|` 换成 `_`
  （控制字符也换掉）。导航截图的日期是车补开始日。
- 附件跟着报销单的行走（调用方 settlement._entry_files 按 data.rows 的行序、行里记账的先后给出，PR-N 黄总 12/4），
  同一笔里的附件按（建立时间、id）排；车补按（开始日、建立时间、id）排。
- `发票/`、`其他凭证/` 两个文件夹条目总写（有车补再写 `导航截图/`），和原版 JSZip 打的包一样（D13）。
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


def safe_part(s: str) -> str:
    """文件名里的一段：`\\/:*?"<>|` 和控制字符换成 `_`（D3）。"""
    return _BAD_CHARS.sub("_", (s or "").strip())


def zip_name(month: str) -> str:
    return f"报销包_{month}.zip"


def print_name(month: str) -> str:
    return f"发票打印版_{month}.pdf"


def docx_name(month: str) -> str:
    return f"车补报销单_{month}.docx"


@dataclass(frozen=True)
class PackFile:
    """要放进 zip 的一个附件：`arcname` 是 zip 里的路径，`key` 是存储位置。"""

    arcname: str
    key: str
    attachment_id: str
    sha256: str
    no: str = ""  # 文件夹里的编号
    label: str = ""  # 是哪一笔：地区或客户、日期、摘要（打印版上的小字，PR-Y）


@dataclass(frozen=True)
class EntryFiles:
    """一笔记账和它的附件（已排好序）。`label` 是地区（出差）或客户（本地）。"""

    label: str
    date: dt.date
    files: tuple[tuple[str, str, str, str, str], ...]  # (附件 id, kind, ext, key, sha256)
    note: str = ""  # 这笔的摘要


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
            who = " ".join(x for x in (e.label.strip(), e.date.isoformat(), e.note.strip()) if x)
            out.append(PackFile(f"{folder}/{name}", key, aid, sha, f"{n[folder]:02d}", who))
    for c in cars:
        route = f"{safe_part(c.origin)}-{safe_part(c.destination)}"
        for aid, ext, key, sha in c.files:
            n[NAV_DIR] += 1
            no, day = f"{n[NAV_DIR]:02d}", c.start_date.isoformat()
            who = f"{c.origin.strip()}-{c.destination.strip()} {day}"
            out.append(PackFile(f"{NAV_DIR}/{no}_{route}_{day}.{ext}", key, aid, sha, no, who))
    return out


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
    *,
    nav: bool = False,
) -> None:
    """写报销包到 `dst`。`documents`：(zip 里的名字, 本机文件)——报销单和车补单；`files`：附件；
    `open_file(key)` 给出附件在本机的路径（找不到抛 FileNotFoundError）。全部流式拷贝，每次最多 1 MB。
    文件夹条目照原版（黄总 11 月样例）：「发票/」「其他凭证/」总是有（没有凭证也是空文件夹），
    有车补时再加「导航截图/」。"""
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for name, path in documents:
            _copy_in(zf, name, path, when)
        for folder in (INVOICE_DIR, OTHER_DIR, *((NAV_DIR,) if nav else ())):
            zf.writestr(_dir_info(folder, when), b"")
        for f in files:
            _copy_in(zf, f.arcname, open_file(f.key), when)


def _dir_info(name: str, when: dt.datetime) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(f"{name}/", date_time=when.timetuple()[:6])
    zi.compress_type = zipfile.ZIP_STORED
    zi.external_attr = (0o40755 << 16) | 0x10  # 目录（Unix 权限 + DOS 目录位）
    return zi


def _copy_in(zf: zipfile.ZipFile, name: str, path: Path, when: dt.datetime) -> None:
    zi = _info(name, when)
    zi.file_size = path.stat().st_size
    with open(path, "rb") as src, zf.open(zi, "w", force_zip64=zi.file_size > 0x7FFFFFFF) as out:
        shutil.copyfileobj(src, out, COPY_CHUNK)
