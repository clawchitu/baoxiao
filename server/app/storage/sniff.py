"""按文件头判断上传文件的类型（REVIEW.md 12.3 第 5 条）：扩展名和 Content-Type 都不信。

只收 JPEG、PNG、WebP、PDF；返回 (mime, 扩展名)，认不出返回 None。
OFD（全电发票）是 ZIP 包，文件头认不出来，另用 `is_ofd` 看包里有没有 OFD.xml。
"""

from __future__ import annotations

import os
import struct
import zipfile
from pathlib import Path

HEAD_BYTES = 16

_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}


def sniff(head: bytes) -> tuple[str, str] | None:
    if head.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        ext = "webp"
    elif head.startswith(b"%PDF-"):
        ext = "pdf"
    else:
        return None
    return _TYPES[ext], ext


ZIP_MAGIC = b"PK\x03\x04"
OFD = ("application/ofd", "ofd")


ZIP_MAX_ENTRIES = 1000
ZIP_MAX_CD = 256 * 1024
_EOCD = b"PK\x05\x06"


def zip_dir_ok(path: Path) -> bool:
    """在交给 zipfile 之前，自己读文件尾的目录结尾记录：带 ZIP64 的一律不收；条目超过 1000 个或中央目录超过 256 KB 的
    不收。zipfile.ZipFile 会把整个中央目录读进内存、每个条目建一个对象，30 万个条目要 160 多 MB（PR #11 Opus 必须修）。
    zipfile 也是在最后 64 KB + 22 字节里找最后一个 EOCD，和这里一致。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            start = max(0, size - (0xFFFF + 22))
            f.seek(start)
            tail = f.read()
            pos = tail.rfind(_EOCD)
            if pos < 0 or len(tail) - pos < 22:
                return False
            _, _, _, _, entries, cd_size, _, _ = struct.unpack("<4sHHHHIIH", tail[pos : pos + 22])
            # 发票用不到 ZIP64：只要有 ZIP64 定位记录就不收。不同 Python 版本的 zipfile 读 ZIP64 记录的位置不一样
            # （按定位记录里的偏移，或紧挨着定位记录前面），我们自己核对的和它实际用的可能不是同一条
            # （PR #11 Codex 第 2 轮必须修）。
            # 定位记录按文件里的绝对位置读：EOCD 带长注释时它可能落在上面读的文件尾之外（PR #11 Codex 第 3 轮）
            loc = start + pos - 20
            if loc >= 0:
                f.seek(loc)
                if f.read(4) == b"PK\x06\x07":
                    return False
            return entries <= ZIP_MAX_ENTRIES and cd_size <= ZIP_MAX_CD
    except (OSError, struct.error):
        return False


def is_ofd(path: Path) -> bool:
    """ZIP 包、根目录有 OFD.xml（GB/T 33190 的入口文件）。先查目录大小（zip_dir_ok），再只读中央目录，不解压。"""
    if not zip_dir_ok(path):
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return any(n.lower() == "ofd.xml" for n in zf.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
