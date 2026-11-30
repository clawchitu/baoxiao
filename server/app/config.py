"""运行配置：全部从环境变量读（deploy/compose.yml），每次调用时读，测试里可以 monkeypatch。"""

from __future__ import annotations

import os

DEFAULT_PUBLIC_ORIGIN = "https://baoxiao.yuanhuishop.cn"
# 开发时 vite dev server 的地址（ALLOW_DEV_ORIGINS=1 才放行；生产 compose 不设）
DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


def database_url() -> str:
    return os.environ["DATABASE_URL"]


def public_origin() -> str:
    return os.environ.get("PUBLIC_ORIGIN", DEFAULT_PUBLIC_ORIGIN).rstrip("/")


def allowed_origins() -> frozenset[str]:
    origins = {public_origin()}
    if os.environ.get("ALLOW_DEV_ORIGINS") == "1":
        origins.update(DEV_ORIGINS)
    return frozenset(origins)


def cookie_secure() -> bool:
    """会话 Cookie 带 Secure。只有 PUBLIC_ORIGIN 本身是 http://（本机开发、e2e）时才不带，生产是 https，一定带。"""
    return not public_origin().startswith("http://")
