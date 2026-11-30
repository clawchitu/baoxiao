"""成员管理（仅管理员）。只管账号，看不到任何人的账（plan.md Q5）。

带资源 id 的接口：id 不是合法 uuid 或不存在一律 404；普通用户一律 403。
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from .. import clock, db
from ..auth import links, sessions
from ..auth.sessions import Admin
from ..errors import ApiError, not_found
from ..schemas import Str
from ..users import HEADER_LIMITS, admin_user_json, lock_user, normalize_phone

router = APIRouter(prefix="/api/admin/users")
u = db.users


def _parse_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise not_found() from None


def _link_json(token: str, purpose: str) -> dict:
    return {"url": links.url_for(token), "purpose": purpose, "expires_in_days": links.LIFETIME.days}


@router.get("")
def list_users(_: Admin) -> dict:
    with db.tx() as conn:
        rows = conn.execute(sa.select(u).order_by(u.c.created_at, u.c.phone)).all()
    return {"users": [admin_user_json(r) for r in rows]}


class CreateIn(BaseModel):
    phone: Str(32)
    name: Str(200)
    is_admin: bool = False


@router.post("", status_code=201)
def create_user(body: CreateIn, admin: Admin) -> dict:
    phone = normalize_phone(body.phone)
    if phone is None:
        raise ApiError(422, "invalid", "请输入 11 位手机号", fields=["phone"])
    name = body.name.strip()
    if not name or len(name) > HEADER_LIMITS["name"]:
        raise ApiError(422, "invalid", f"请填姓名（最多 {HEADER_LIMITS['name']} 个字）", fields=["name"])
    now = clock.now()
    with db.tx() as conn:
        inserted = conn.execute(
            insert(u)
            .values(id=uuid.uuid4(), phone=phone, name=name, is_admin=body.is_admin, status="invited", created_at=now)
            .on_conflict_do_nothing(index_elements=["phone"])
            .returning(u)
        ).first()
        token = links.issue(conn, inserted.id, "setup", admin.id) if inserted else None
    if inserted is None:
        raise ApiError(409, "phone_taken", "这个手机号已经有账号了")
    return {"user": admin_user_json(inserted), "link": _link_json(token, "setup")}


def _lock_target(conn: sa.Connection, user_id: uuid.UUID) -> sa.Row:
    row = lock_user(conn, user_id=user_id)
    if row is None:
        raise not_found()
    return row


@router.post("/{user_id}/disable")
def disable_user(user_id: str, admin: Admin) -> dict:
    target_id = _parse_id(user_id)
    if target_id == admin.id:
        raise ApiError(400, "cannot_disable_self", "不能停用自己")
    now = clock.now()
    with db.tx() as conn:
        # 先锁住全部管理员的行再数：两个管理员同时互相停用时串行，不会把管理员停光
        # （加锁顺序：users 多行按 id 升序；FOR NO KEY UPDATE 不挡别的事务往 sessions、password_links 插行）
        conn.execute(sa.select(u.c.id).where(u.c.is_admin).order_by(u.c.id).with_for_update(key_share=True)).all()
        target = _lock_target(conn, target_id)
        if target.is_admin and target.status == "active":
            others = conn.execute(
                sa.select(sa.func.count()).where(u.c.is_admin, u.c.status == "active", u.c.id != target.id)
            ).scalar_one()
            if others == 0:
                raise ApiError(400, "last_admin", "不能停用最后一个管理员")
        row = conn.execute(sa.update(u).where(u.c.id == target.id).values(status="disabled").returning(u)).one()
        # 停用立刻生效：作废没用过的设置密码链接，删掉全部会话（顺序：password_links → sessions）
        links.revoke_unused(conn, target.id, now)
        sessions.delete_user_sessions(conn, target.id)
    return {"user": admin_user_json(row)}


@router.post("/{user_id}/enable")
def enable_user(user_id: str, _: Admin) -> dict:
    target_id = _parse_id(user_id)
    with db.tx() as conn:
        target = _lock_target(conn, target_id)
        status = target.status
        if status == "disabled":
            # 设过密码的恢复成 active；还没设过的回到 invited（要重新出链接）
            status = "active" if target.password_hash else "invited"
        row = conn.execute(sa.update(u).where(u.c.id == target.id).values(status=status).returning(u)).one()
    return {"user": admin_user_json(row)}


@router.post("/{user_id}/reset-link")
def reset_link(user_id: str, admin: Admin) -> dict:
    target_id = _parse_id(user_id)
    with db.tx() as conn:
        target = _lock_target(conn, target_id)
        if target.status == "disabled":
            disabled = True
        else:
            disabled = False
            purpose = links.purpose_for(target.password_hash)
            token = links.issue(conn, target.id, purpose, admin.id)
    if disabled:
        raise ApiError(400, "disabled", "账号已停用，先启用再重置密码")
    return {"user": admin_user_json(target), "link": _link_json(token, purpose)}
