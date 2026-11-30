"""账号的公共小函数：手机号规范化、返回给前端的字段。"""

from __future__ import annotations

import re
import uuid
from typing import Any

import sqlalchemy as sa

PHONE_RE = re.compile(r"^1[0-9]{10}$")
# 表头四项的长度上限（字符数）
HEADER_LIMITS = {"name": 20, "dept": 40, "title": 40, "phone_display": 30}


def normalize_phone(raw: str) -> str | None:
    """去掉空格和短横线；不是 11 位、1 开头的手机号返回 None。"""
    p = re.sub(r"[\s\-]", "", raw or "")
    return p if PHONE_RE.fullmatch(p) else None


def me_json(u: Any) -> dict:
    """当前用户（GET /api/me、登录、设置密码的返回）：账号信息和表头四项。"""
    return {
        "id": str(u.id),
        "phone": u.phone,
        "is_admin": u.is_admin,
        "name": u.name,
        "dept": u.dept,
        "title": u.title,
        "phone_display": u.phone_display,
    }


def admin_user_json(u: Any) -> dict:
    """成员管理列表里的一行：只有账号信息，不含任何账目数据（plan.md Q5：管理员看不到别人的账）。"""
    return {
        "id": str(u.id),
        "phone": u.phone,
        "name": u.name,
        "dept": u.dept,
        "status": u.status,
        "is_admin": u.is_admin,
        "has_password": u.password_hash is not None,
        "created_at": u.created_at.isoformat(),
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
    }


def lock_user(conn: sa.Connection, *, user_id: uuid.UUID | None = None, phone: str | None = None) -> sa.Row | None:
    """锁住一个账号行（FOR NO KEY UPDATE：不挡往 sessions、password_links 里插指向它的行）。

    全仓库的加锁顺序（app/db.py 文件头）：login_failures → users → password_links → sessions。
    """
    from . import db

    u = db.users
    q = sa.select(u).with_for_update(key_share=True)
    q = q.where(u.c.id == user_id) if user_id is not None else q.where(u.c.phone == phone)
    return conn.execute(q).first()
