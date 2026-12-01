"""按文件头判断上传文件的类型（REVIEW.md 12.3 第 5 条）：扩展名和 Content-Type 都不信。

只收 JPEG、PNG、WebP、PDF；返回 (mime, 扩展名)，认不出返回 None。
OFD（全电发票）是 ZIP 包，文件头认不出来，另用 `is_ofd` 看包里有没有 OFD.xml。
"""

from __future__ import annotations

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


def is_ofd(path: Path) -> bool:
    """ZIP 包、根目录有 OFD.xml（GB/T 33190 的入口文件）。只读中央目录，不解压。"""
    try:
        with zipfile.ZipFile(path) as zf:
            return any(n.lower() == "ofd.xml" for n in zf.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
