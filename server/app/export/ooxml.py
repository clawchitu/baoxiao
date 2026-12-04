"""xlsx、docx 共用：XML 文字转义，按模板 zip 重写一个部件、其他部件原样写回。"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable

# XML 1.0 允许的字符之外的一律去掉（保留 \t \n \r）
_ILLEGAL_XML = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def xml_text(s: str) -> str:
    s = _ILLEGAL_XML.sub("", str(s))
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def rewrite_part(template_bytes: bytes, part: str, transform: Callable[[str], str]) -> bytes:
    """只改 `part`，见 rewrite_parts。"""
    return rewrite_parts(template_bytes, {part: transform})


def rewrite_parts(template_bytes: bytes, transforms: dict[str, Callable[[str], str]]) -> bytes:
    """只改 `transforms` 里的部件（按 UTF-8 文本交给对应的函数）；其他部件按模板 zip 里的顺序、压缩方式、时间戳、
    属性原样写回，内容逐字节相同。模板里缺任何一个要改的部件就报错。"""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(template_bytes)) as src, zipfile.ZipFile(out, "w") as dst:
        found = set()
        for info in src.infolist():
            data = src.read(info)
            if info.filename in transforms:
                found.add(info.filename)
                data = transforms[info.filename](data.decode("utf-8")).encode("utf-8")
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            zi.create_system = info.create_system
            zi.comment = info.comment
            dst.writestr(zi, data)
        missing = sorted(set(transforms) - found)
        if missing:
            raise ValueError("模板里没有 " + "、".join(missing))
    return out.getvalue()
