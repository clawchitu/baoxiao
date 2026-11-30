"""登录、退出。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from .. import clock, db
from ..auth import lockout, passwords, sessions
from ..auth.tokens import token_hash
from ..errors import ApiError
from ..schemas import Str
from ..users import lock_user, me_json, normalize_phone

router = APIRouter(prefix="/api/auth")

BAD_CREDENTIALS = "手机号或密码不对"


class LoginIn(BaseModel):
    phone: Str(32)
    password: Str(passwords.MAX_LENGTH)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response) -> dict:
    phone = normalize_phone(body.phone)
    if phone is None:
        raise ApiError(422, "invalid", "请输入 11 位手机号", fields=["phone"])
    u = db.users
    lockout.cleanup(clock.now())
    for _ in range(2):
        now = clock.now()
        # ① 事务外：看一眼锁定、取口令哈希（不加锁），再在事务外算 argon2（不占连接、不持锁）
        with db.tx() as conn:
            until = lockout.current_lock(conn, phone, now)
            seen = conn.execute(sa.select(u.c.password_hash).where(u.c.phone == phone)).first()
        if until is not None:
            raise lockout.locked_error(until)
        seen_hash = seen.password_hash if seen else None
        ok = passwords.verify_password(seen_hash, body.password)
        # ② 事务里按顺序加锁（login_failures → users），锁内重新判断锁定和账号状态，再决定发不发会话：
        #    停用先提交的话这里看到的就是 disabled，不会在停用之后发出会话
        outcome: ApiError | None = None
        stale = False
        with db.tx() as conn:
            counter = lockout.lock_row(conn, phone, now)
            if counter.locked_until is not None:
                outcome = lockout.locked_error(counter.locked_until)
            else:
                user = lock_user(conn, phone=phone)
                if (user.password_hash if user else None) != seen_hash:
                    stale = True  # 口令刚被改过（改密码、用了重置链接）：按新的哈希重来一次
                elif ok and user.status == "active":
                    lockout.clear(conn, phone)
                    conn.execute(sa.update(u).where(u.c.id == user.id).values(last_login_at=now))
                    token = sessions.create_session(conn, user.id, request.headers.get("user-agent", ""))
                elif ok and user.status == "disabled":
                    # 只有输对了密码才告诉对方账号已停用：不知道密码的人看到的永远是「手机号或密码不对」
                    outcome = ApiError(403, "disabled", "账号已停用，请联系管理员")
                else:
                    until = lockout.record_failure(conn, counter, now)
                    outcome = (
                        lockout.locked_error(until) if until else ApiError(401, "bad_credentials", BAD_CREDENTIALS)
                    )
        if stale:
            continue
        if outcome is not None:
            raise outcome
        sessions.set_cookie(response, token)
        return me_json(user)
    # 两次都碰上口令正在被改：按没登录上处理，不计失败
    raise ApiError(401, "bad_credentials", BAD_CREDENTIALS)


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    token = request.cookies.get(sessions.COOKIE)
    if token:
        with db.tx() as conn:
            conn.execute(sa.delete(db.sessions).where(db.sessions.c.token_hash == token_hash(token)))
    response = Response(status_code=204)
    sessions.clear_cookie(response)
    return response
