"""联想：本人用过的客户名、出差地点，按最近使用排序，最多 10 个（design.md 第 8 节第 8 条：减少手误分成两行）。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter

from .. import db
from ..auth.sessions import Me

router = APIRouter(prefix="/api/suggest")
LIMIT = 10


def _like(q: str) -> str:
    esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def _suggest(col, used_at, user_col, user_id, q: str, extra=()) -> list[str]:
    stmt = (
        sa.select(col)
        .where(user_col == user_id, *extra)
        .group_by(col)
        .order_by(sa.func.max(used_at).desc(), col)
        .limit(LIMIT)
    )
    # 查询参数不走请求体的 Str 校验：NUL 去掉（Postgres 的 text 存不了，会 500）
    q = (q or "").replace("\x00", "").strip()[:50]
    if q:
        stmt = stmt.where(col.ilike(_like(q), escape="\\"))
    with db.tx() as conn:
        return list(conn.execute(stmt).scalars())


@router.get("/clients")
def clients(user: Me, q: str = "") -> dict:
    e = db.entries
    return {"items": _suggest(e.c.client, e.c.updated_at, e.c.user_id, user.id, q, (e.c.mode == "local",))}


@router.get("/regions")
def regions(user: Me, q: str = "") -> dict:
    t = db.trips
    return {"items": _suggest(t.c.region, t.c.updated_at, t.c.user_id, user.id, q)}
