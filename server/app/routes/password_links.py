"""一次性设置密码链接：打开校验、设密码并直接登录。无效、过期、用过、作废、账号已停用一律 404。

令牌只放在请求体里（不在路径上），访问日志里不会出现。
"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from .. import clock, db
from ..auth import links, lockout, passwords, sessions
from ..errors import ApiError
from ..schemas import Str
from ..users import HEADER_LIMITS, lock_user, me_json

router = APIRouter(prefix="/api/password-links")

TOKEN_MAX = 128


def _gone() -> ApiError:
    return ApiError(404, "link_invalid", "链接已失效，请联系管理员重新发")


class CheckIn(BaseModel):
    token: Str(TOKEN_MAX)


@router.post("/check")
def check_link(body: CheckIn) -> dict:
    """打开链接时先核一下：有效就返回手机号、用途、姓名、部门。只读，不改库。"""
    with db.tx() as conn:
        row = links.find_valid(conn, body.token)
    if row is None:
        raise _gone()
    return {"phone": row.phone, "purpose": row.purpose, "name": row.name, "dept": row.dept}


class UseIn(BaseModel):
    token: Str(TOKEN_MAX)
    password: Str(passwords.MAX_LENGTH)
    name: Str(200) | None = None
    dept: Str(200) | None = None


@router.post("/use")
def use_link(body: UseIn, request: Request, response: Response) -> dict:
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
    # ① 不加锁查出是哪条链接、哪个账号；在事务外算好新密码的哈希
    with db.tx() as conn:
        found = links.find_valid(conn, body.token)
    if found is None:
        raise _gone()
    new_hash = passwords.hash_password(body.password)
    now = clock.now()
    u = db.users
    user = None
    # ② 按顺序加锁：login_failures → users → password_links → sessions，锁内再核一遍
    with db.tx() as conn:
        lockout.lock_row(conn, found.phone, now)
        target = lock_user(conn, user_id=found.user_id)
        link = links.lock_valid(conn, found.id, now) if target is not None and target.status != "disabled" else None
        if link is not None:
            values: dict = {"password_hash": new_hash, "status": "active", "last_login_at": now}
            if link.purpose == "setup":
                values.update(extra)  # 首次设置可以顺带填姓名、部门；重置时忽略
            user = conn.execute(sa.update(u).where(u.c.id == target.id).values(**values).returning(u)).one()
            conn.execute(sa.update(links.pl).where(links.pl.c.id == link.id).values(used_at=now))
            lockout.clear(conn, user.phone)
            # 其他会话全部失效（重置密码时把可能被别人拿着的旧会话踢掉），再发一个新的
            sessions.delete_user_sessions(conn, user.id)
            token_out = sessions.create_session(conn, user.id, request.headers.get("user-agent", ""))
    if user is None:
        raise _gone()
    sessions.set_cookie(response, token_out)
    return me_json(user)
