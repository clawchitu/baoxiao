"""随机令牌：32 字节，库里只存 sha256（会话、设置密码链接、下载链接共用）。"""

from __future__ import annotations

import hashlib
import secrets


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
