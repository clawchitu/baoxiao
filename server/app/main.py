"""出差报销小助手 云端版：FastAPI 入口。

前端构建产物（web/dist）由这里直接提供：/api/* 和 /healthz 之外的路径都回落到 index.html（前端路由）。
"""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import backup_status, errors, logredact
from .auth.csrf import csrf_guard
from .routes import (
    admin_users,
    amap,
    attachments,
    auth,
    car_trips,
    entries,
    me,
    password_links,
    settings,
    settle,
    stats,
    suggest,
    summary,
    trips,
)

WEB_DIST = Path(os.environ.get("WEB_DIST", Path(__file__).resolve().parents[2] / "web" / "dist"))

app = FastAPI(title="baoxiao", docs_url=None, redoc_url=None, openapi_url=None)
errors.install(app)
logredact.install()

# 安全响应头由应用自己给（Caddy 那边只加 HSTS，见 deploy/README.md），以后改 CSP 不用动元辉仓库。
# img-src 带 blob:/data:：附件预览和手机端压缩用；frame-src/object-src 带 blob:：PDF 预览。
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
    "font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; object-src 'self' blob:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
}


# 写操作防跨站（先注册的在里层：403 也会带上安全响应头）
app.middleware("http")(csrf_guard)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


# 两个探活地址不登录就能访问，安全响应头和别的接口一样（上面的中间件给），另外不许缓存：探测每次都要现查。
NO_STORE = {"Cache-Control": "no-store"}


@app.get("/healthz")
def healthz() -> JSONResponse:
    return JSONResponse({"ok": True}, headers=NO_STORE)


@app.get("/healthz/backup")
def healthz_backup() -> JSONResponse:
    """备份是否正常（PR-E）：上次成功在 30 小时内、磁盘剩余 > 10% 时 200，否则 503。本机探测不是 200 就发 Bark。"""
    ok, body = backup_status.check()
    return JSONResponse(body, status_code=200 if ok else 503, headers=NO_STORE)


for r in (
    auth.router,
    me.router,
    password_links.router,
    admin_users.router,
    trips.router,
    entries.router,
    attachments.router,
    car_trips.router,
    settings.router,
    amap.router,
    suggest.router,
    summary.router,
    settle.router,
    stats.router,
):
    app.include_router(r)


# 必须在所有 /api 路由之后注册
@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_not_found(rest: str) -> JSONResponse:
    # 没有匹配到的 /api 路径一律 404 JSON，不回落到前端页面
    return JSONResponse({"error": "not_found"}, status_code=404)


if (WEB_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    index = WEB_DIST / "index.html"
    # 构建产物根目录下的静态文件（图标等）直接给；其余回落到 index.html
    if path == "api" or path.startswith("api/"):
        return JSONResponse({"error": "not_found"}, status_code=404)
    try:
        candidate = (WEB_DIST / path).resolve()
        is_static = bool(path) and candidate.is_file() and WEB_DIST.resolve() in candidate.parents
    except (ValueError, OSError):
        # 路径里有 NUL 或单段超长（扫描器才会发）：当作前端路由处理，不 500
        is_static = False
    if is_static:
        return FileResponse(candidate)
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"error": "web_not_built"}, status_code=404)
