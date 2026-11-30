"""登录、退出。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from .. import clock, db
from ..auth import lockout, passwords, sessions
from ..auth.tokens import token_hash
from ..errors import ApiError
from ..users import me_json, normalize_phone

router = APIRouter(prefix="/api/auth")

BAD_CREDENTIALS = "手机号或密码不对"


class LoginIn(BaseModel):
    phone: str = Field(max_length=32)
    password: str = Field(max_length=passwords.MAX_LENGTH)


def _locked(until) -> ApiError:
    local = until.astimezone(clock.TZ)
    retry = max(1, int((until - clock.now()).total_seconds()))
    return ApiError(
        429,
        "locked",
        f"已锁定，{local:%H:%M} 后再试",
        headers={"Retry-After": str(retry)},
        locked_until=local.isoformat(),
    )


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response) -> dict:
    phone = normalize_phone(body.phone)
    if phone is None:
        raise ApiError(422, "invalid", "请输入 11 位手机号", fields=["phone"])
    now = clock.now()
    u = db.users
    outcome: ApiError | None = None
    token: str | None = None
    with db.tx() as conn:
        counter = lockout.lock_row(conn, phone, now)
        if counter.locked_until is not None:
            outcome = _locked(counter.locked_until)
        else:
            user = conn.execute(sa.select(u).where(u.c.phone == phone)).first()
            ok = passwords.verify_password(user.password_hash if user else None, body.password)
            if ok and user.status == "active":
                lockout.clear(conn, phone)
                conn.execute(sa.update(u).where(u.c.id == user.id).values(last_login_at=now))
                token = sessions.create_session(conn, user.id, request.headers.get("user-agent", ""))
            elif ok and user.status == "disabled":
                # 只有输对了密码才告诉对方账号已停用：不知道密码的人看到的永远是「手机号或密码不对」
                outcome = ApiError(403, "disabled", "账号已停用，请联系管理员")
            else:
                until = lockout.record_failure(conn, counter, now)
                outcome = _locked(until) if until else ApiError(401, "bad_credentials", BAD_CREDENTIALS)
    if outcome is not None:
        raise outcome
    sessions.set_cookie(response, token)
    return me_json(user)


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    token = request.cookies.get(sessions.COOKIE)
    if token:
        with db.tx() as conn:
            conn.execute(sa.delete(db.sessions).where(db.sessions.c.token_hash == token_hash(token)))
    response = Response(status_code=204)
    sessions.clear_cookie(response)
    return response
