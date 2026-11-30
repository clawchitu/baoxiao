"""请求体里的字符串：限长，并拒绝 NUL 字符（Postgres 的 text 存不了 \\x00，放进去会在写库时 500）。"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, Field


def _no_nul(v: str) -> str:
    if "\x00" in v:
        raise ValueError("不能含有控制字符")
    return v


def Str(max_length: int):  # noqa: N802 —— 当类型用
    return Annotated[str, Field(max_length=max_length), AfterValidator(_no_nul)]
