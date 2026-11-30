"""时钟：一律按 Asia/Shanghai（plan.md L6-8）。

业务代码取「现在」「今天」只走这里，不直接调 datetime.now() / date.today()；测试里用 set_now() 换成假时钟，不 sleep。
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")

_override: Callable[[], dt.datetime] | None = None


def now() -> dt.datetime:
    """带时区的当前时间（Asia/Shanghai）。"""
    if _override is not None:
        v = _override()
        if v.tzinfo is None:
            raise ValueError("假时钟必须带时区")
        return v.astimezone(TZ)
    return dt.datetime.now(TZ)


def today() -> dt.date:
    return now().date()


def set_now(fn: Callable[[], dt.datetime] | None) -> None:
    """测试用：换成假时钟；传 None 恢复真时钟。"""
    global _override
    _override = fn
