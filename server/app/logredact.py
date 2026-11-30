"""访问日志里不出现令牌（REVIEW.md 12.1 ③：令牌不进日志）。

设置密码链接的令牌放在 URL 片段（/set-password#<令牌>）和请求体里，本来就不进访问日志。
这里是兜底：uvicorn 的访问日志记完整路径，万一有人把令牌拼进路径（/set-password/<令牌>），也换成 ***。
免登录下载链接 /d/<令牌>（PR-D）的令牌只能放在路径里（微信里转给电脑点开就要能下），这里换成 ***。
"""

from __future__ import annotations

import logging
import re

# 路径里带令牌的前缀
TOKEN_PATHS = re.compile(r"(/set-password/|/d/)[^/?#\s]+")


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
