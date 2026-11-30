"""当前用户、个人表头、改密码。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import db
from ..auth import passwords, sessions
from ..auth.sessions import Me
from ..errors import ApiError
from ..users import HEADER_LIMITS, me_json

router = APIRouter(prefix="/api/me")


@router.get("")
def get_me(user: Me) -> dict:
    return me_json(user)


class HeaderIn(BaseModel):
    # 先放宽到 200 字收进来，去掉首尾空格后再按 HEADER_LIMITS 判断，提示到具体哪一项
    name: str = Field(max_length=200)
    dept: str = Field(max_length=200)
    title: str = Field(max_length=200)
    phone_display: str = Field(max_length=200)


LABELS = {"name": "姓名", "dept": "部门", "title": "职务", "phone_display": "电话"}


@router.put("/header")
def put_header(body: HeaderIn, user: Me) -> dict:
    values = {k: getattr(body, k).strip() for k in HEADER_LIMITS}
    for k, limit in HEADER_LIMITS.items():
        if len(values[k]) > limit:
            raise ApiError(422, "invalid", f"{LABELS[k]}最多 {limit} 个字", fields=[k])
    u = db.users
    with db.tx() as conn:
        row = conn.execute(sa.update(u).where(u.c.id == user.id).values(**values).returning(u)).one()
    return me_json(row)


class PasswordIn(BaseModel):
    old_password: str = Field(max_length=passwords.MAX_LENGTH)
    new_password: str = Field(max_length=passwords.MAX_LENGTH)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, user: Me) -> None:
    problem = passwords.check_policy(body.new_password)
    if problem:
        raise ApiError(422, "invalid", problem, fields=["new_password"])
    u = db.users
    with db.tx() as conn:
        current = conn.execute(sa.select(u.c.password_hash).where(u.c.id == user.id).with_for_update()).scalar_one()
        if not passwords.verify_password(current, body.old_password):
            wrong = True
        else:
            wrong = False
            conn.execute(
                sa.update(u).where(u.c.id == user.id).values(password_hash=passwords.hash_password(body.new_password))
            )
            # 其他会话全部失效，当前这个保留
            sessions.delete_user_sessions(conn, user.id, keep=user.session_id)
    if wrong:
        raise ApiError(400, "wrong_password", "原密码不对", fields=["old_password"])
