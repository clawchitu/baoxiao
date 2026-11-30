"""一次性设置密码链接（建号和重置共用，plan.md O3）：7 天有效，用一次就失效；
同一用户新出一条时，之前没用过的全部作废。令牌 32 字节随机，库里只存 sha256。"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

import sqlalchemy as sa

from .. import clock, config, db
from .tokens import new_token, token_hash

LIFETIME = dt.timedelta(days=7)
Purpose = Literal["setup", "reset"]

pl = db.password_links


def url_for(token: str) -> str:
    return f"{config.public_origin()}/set-password/{token}"


def revoke_unused(conn: sa.Connection, user_id: uuid.UUID, now: dt.datetime) -> None:
    conn.execute(
        sa.update(pl)
        .where(pl.c.user_id == user_id, pl.c.used_at.is_(None), pl.c.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def issue(conn: sa.Connection, user_id: uuid.UUID, purpose: Purpose, created_by: uuid.UUID | None) -> str:
    """出一条新链接，返回明文令牌（只给管理员看一次，不落库、不进日志）。"""
    now = clock.now()
    revoke_unused(conn, user_id, now)
    token = new_token()
    conn.execute(
        sa.insert(pl).values(
            id=uuid.uuid4(),
            token_hash=token_hash(token),
            user_id=user_id,
            purpose=purpose,
            expires_at=now + LIFETIME,
            created_by=created_by,
            created_at=now,
        )
    )
    return token


def purpose_for(password_hash: str | None) -> Purpose:
    """还没设过密码的出 setup（可以顺带填姓名、部门），设过的出 reset。"""
    return "reset" if password_hash else "setup"


def find_valid(conn: sa.Connection, token: str, *, for_update: bool = False) -> sa.Row | None:
    """有效 = 没用过、没作废、没过期、账号没停用。"""
    u = db.users
    q = (
        sa.select(pl.c.id, pl.c.purpose, pl.c.user_id, u.c.phone, u.c.name, u.c.dept)
        .select_from(pl.join(u, u.c.id == pl.c.user_id))
        .where(
            pl.c.token_hash == token_hash(token),
            pl.c.used_at.is_(None),
            pl.c.revoked_at.is_(None),
            pl.c.expires_at > clock.now(),
            u.c.status != "disabled",
        )
    )
    if for_update:
        # 同时锁住账号行：和「停用」串行，停用先提交的话这里查不到（不会把停用的账号又设成 active）
        q = q.with_for_update(of=(pl, u))
    return conn.execute(q).first()
