"""按文件头判断上传文件的类型（REVIEW.md 12.3 第 5 条）：扩展名和 Content-Type 都不信。

只收 JPEG、PNG、WebP、PDF；返回 (mime, 扩展名)，认不出返回 None。
"""

from __future__ import annotations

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


def mime_of(ext: str) -> str:
    return _TYPES[ext]
