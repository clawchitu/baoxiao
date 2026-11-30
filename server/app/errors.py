"""接口错误统一成 {"error": 代码, "message": 中文提示, ...}，前端按 error 判断、直接显示 message。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, error: str, message: str, headers: dict[str, str] | None = None, **extra: Any):
        self.status = status
        self.error = error
        self.message = message
        self.headers = headers
        self.extra = extra


def not_found() -> ApiError:
    return ApiError(404, "not_found", "没有找到")


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.error, "message": exc.message, **exc.extra}, status_code=exc.status, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # 不回显输入值（可能是口令）：只给字段名
        fields = sorted({".".join(str(p) for p in e.get("loc", ())[1:]) for e in exc.errors()} - {""})
        return JSONResponse({"error": "invalid", "message": "填写的内容不对", "fields": fields}, status_code=422)
