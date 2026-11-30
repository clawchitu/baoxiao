"""一次性设置密码链接：打开校验、设密码并直接登录。无效、过期、用过、作废、账号已停用一律 404。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from .. import clock, db
from ..auth import links, lockout, passwords, sessions
from ..errors import ApiError
from ..users import HEADER_LIMITS, me_json

router = APIRouter(prefix="/api/password-links")

TOKEN_MAX = 128


def _gone() -> ApiError:
    return ApiError(404, "link_invalid", "链接已失效，请联系管理员重新发")


@router.get("/{token}")
def check_link(token: str) -> dict:
    if len(token) > TOKEN_MAX:
        raise _gone()
    with db.tx() as conn:
        row = links.find_valid(conn, token)
    if row is None:
        raise _gone()
    return {"phone": row.phone, "purpose": row.purpose, "name": row.name, "dept": row.dept}


class SetPasswordIn(BaseModel):
    password: str = Field(max_length=passwords.MAX_LENGTH)
    name: str | None = Field(default=None, max_length=200)
    dept: str | None = Field(default=None, max_length=200)


@router.post("/{token}")
def use_link(token: str, body: SetPasswordIn, request: Request, response: Response) -> dict:
    problem = passwords.check_policy(body.password)
    if problem:
        raise ApiError(422, "invalid", problem, fields=["password"])
    extra: dict[str, str] = {}
    for k in ("name", "dept"):
        v = getattr(body, k)
        if v is not None and v.strip():
            v = v.strip()
            if len(v) > HEADER_LIMITS[k]:
                raise ApiError(422, "invalid", f"最多 {HEADER_LIMITS[k]} 个字", fields=[k])
            extra[k] = v
    if len(token) > TOKEN_MAX:
        raise _gone()
    now = clock.now()
    u = db.users
    with db.tx() as conn:
        link = links.find_valid(conn, token, for_update=True)
        if link is None:
            user = None
        else:
            values: dict = {"password_hash": passwords.hash_password(body.password), "status": "active"}
            values["last_login_at"] = now
            if link.purpose == "setup":
                values.update(extra)  # 首次设置可以顺带填姓名、部门；重置时忽略
            user = conn.execute(sa.update(u).where(u.c.id == link.user_id).values(**values).returning(u)).one()
            conn.execute(sa.update(links.pl).where(links.pl.c.id == link.id).values(used_at=now))
            # 其他会话全部失效（重置密码时把可能被别人拿着的旧会话踢掉），再发一个新的
            sessions.delete_user_sessions(conn, user.id)
            lockout.clear(conn, user.phone)
            token_out = sessions.create_session(conn, user.id, request.headers.get("user-agent", ""))
    if user is None:
        raise _gone()
    sessions.set_cookie(response, token_out)
    return me_json(user)
