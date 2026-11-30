"""服务端会话：Cookie `bx_session` 里是随机令牌，库里只存它的 sha256。

- 30 天滑动续期：每次带会话的请求把 expires_at 续到 now+30 天，但最多每小时写一次库（同时重发 Cookie，
  浏览器那边的 Max-Age 也跟着续）。
- 只认 status = active 的账号：停用时删掉全部会话，即使漏删，停用状态下旧 Cookie 也一律 401。
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends, Request, Response

from .. import clock, config, db
from ..errors import ApiError
from .tokens import new_token, token_hash

COOKIE = "bx_session"
LIFETIME = dt.timedelta(days=30)
RENEW_EVERY = dt.timedelta(hours=1)
USER_AGENT_MAX = 300


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    session_id: uuid.UUID
    phone: str
    is_admin: bool
    name: str
    dept: str
    title: str
    phone_display: str


def create_session(conn: sa.Connection, user_id: uuid.UUID, user_agent: str) -> str:
    """新建会话，返回明文令牌（只放进 Cookie，不落库、不进日志）。"""
    now = clock.now()
    token = new_token()
    conn.execute(sa.delete(db.sessions).where(db.sessions.c.user_id == user_id, db.sessions.c.expires_at <= now))
    conn.execute(
        sa.insert(db.sessions).values(
            id=uuid.uuid4(),
            token_hash=token_hash(token),
            user_id=user_id,
            expires_at=now + LIFETIME,
            user_agent=(user_agent or "")[:USER_AGENT_MAX],
            created_at=now,
            last_seen_at=now,
        )
    )
    return token


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(LIFETIME.total_seconds()),
        path="/",
        httponly=True,
        secure=config.cookie_secure(),
        samesite="lax",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=config.cookie_secure(), samesite="lax")


def unauthorized() -> ApiError:
    return ApiError(401, "unauthorized", "请先登录")


def current_user(request: Request, response: Response) -> CurrentUser:
    """依赖：当前登录用户。没登录、会话过期、账号不是 active 一律 401。"""
    token = request.cookies.get(COOKIE)
    if not token:
        raise unauthorized()
    now = clock.now()
    s, u = db.sessions, db.users
    with db.tx() as conn:
        row = conn.execute(
            sa.select(
                s.c.id.label("session_id"),
                s.c.expires_at,
                s.c.last_seen_at,
                u.c.id,
                u.c.phone,
                u.c.is_admin,
                u.c.status,
                u.c.name,
                u.c.dept,
                u.c.title,
                u.c.phone_display,
            )
            .select_from(s.join(u, u.c.id == s.c.user_id))
            .where(s.c.token_hash == token_hash(token))
        ).first()
        valid = row is not None and row.expires_at > now and row.status == "active"
        if row is not None and not valid:
            # 过期或账号不是 active：顺手删掉这条会话（先提交再报 401，不在事务里抛异常）
            conn.execute(sa.delete(s).where(s.c.id == row.session_id))
        elif valid and now - row.last_seen_at >= RENEW_EVERY:
            conn.execute(
                sa.update(s).where(s.c.id == row.session_id).values(expires_at=now + LIFETIME, last_seen_at=now)
            )
            set_cookie(response, token)
    if not valid:
        raise unauthorized()
    return CurrentUser(
        id=row.id,
        session_id=row.session_id,
        phone=row.phone,
        is_admin=row.is_admin,
        name=row.name,
        dept=row.dept,
        title=row.title,
        phone_display=row.phone_display,
    )


Me = Annotated[CurrentUser, Depends(current_user)]


def require_admin(user: Me) -> CurrentUser:
    if not user.is_admin:
        raise ApiError(403, "forbidden", "只有管理员能做这件事")
    return user


Admin = Annotated[CurrentUser, Depends(require_admin)]


def delete_user_sessions(conn: sa.Connection, user_id: uuid.UUID, keep: uuid.UUID | None = None) -> None:
    q = sa.delete(db.sessions).where(db.sessions.c.user_id == user_id)
    if keep is not None:
        q = q.where(db.sessions.c.id != keep)
    conn.execute(q)
