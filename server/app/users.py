"""账号的公共小函数：手机号规范化、返回给前端的字段。"""

from __future__ import annotations

import re
from typing import Any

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
