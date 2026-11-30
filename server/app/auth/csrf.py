"""写操作防跨站（plan.md 技术栈「防跨站」、REVIEW.md 12.3 第 4 条）。

所有非 GET/HEAD/OPTIONS 的 /api/* 请求（登录也算）必须带 `X-Requested-With: baoxiao`；
带了 Origin 的，Origin 必须是 PUBLIC_ORIGIN（ALLOW_DEV_ORIGINS=1 时另外放行 vite 开发地址）。不满足一律 403。
自定义请求头让跨站的表单和简单请求带不上（浏览器要先预检，而我们不回 CORS 头）；Origin 再兜一层。
"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from .. import config

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
HEADER = "x-requested-with"
HEADER_VALUE = "baoxiao"


def is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def check(request: Request) -> bool:
    if request.method in SAFE_METHODS or not is_api(request.url.path):
        return True
    if request.headers.get(HEADER) != HEADER_VALUE:
        return False
    origin = request.headers.get("origin")
    return origin is None or origin in config.allowed_origins()


async def csrf_guard(request: Request, call_next):
    if not check(request):
        return JSONResponse({"error": "csrf", "message": "请求来源不对，请刷新页面再试"}, status_code=403)
    return await call_next(request)
