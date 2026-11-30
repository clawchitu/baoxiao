"""访问日志里不出现令牌（REVIEW.md 12.1 ③：令牌不进日志）。

设置密码链接的令牌放在 URL 片段（/set-password#<令牌>）和请求体里，本来就不进访问日志。
这里是兜底：uvicorn 的访问日志记完整路径，万一有人把令牌拼进路径（/set-password/<令牌>），也换成 ***。
以后路径里带令牌的接口（PR11 的免登录下载链接）加到 TOKEN_PATHS。
"""

from __future__ import annotations

import logging
import re

# 路径里带令牌的前缀；PR11 的免登录下载链接加在这里
TOKEN_PATHS = re.compile(r"(/set-password/)[^/?#\s]+")


def redact(path: str) -> str:
    return TOKEN_PATHS.sub(r"\1***", path)


class RedactTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True


def install() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactTokens) for f in logger.filters):
        logger.addFilter(RedactTokens())
