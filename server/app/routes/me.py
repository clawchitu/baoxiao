"""当前用户、个人表头、改密码。"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel

from .. import clock, db
from ..auth import links, lockout, passwords, sessions
from ..auth.sessions import Me
from ..errors import ApiError
from ..schemas import Str
from ..users import HEADER_LIMITS, me_json

router = APIRouter(prefix="/api/me")


@router.get("")
def get_me(user: Me) -> dict:
    return me_json(user)


class HeaderIn(BaseModel):
    # 先放宽到 200 字收进来，去掉首尾空格后再按 HEADER_LIMITS 判断，提示到具体哪一项
    name: Str(200)
    dept: Str(200)
    title: Str(200)
    phone_display: Str(200)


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
    old_password: Str(passwords.MAX_LENGTH)
    new_password: Str(passwords.MAX_LENGTH)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, user: Me) -> None:
    problem = passwords.check_policy(body.new_password)
    if problem:
        raise ApiError(422, "invalid", problem, fields=["new_password"])
    u = db.users
    now = clock.now()
    outcome: ApiError | None = None
    with db.tx() as conn:
        counter = lockout.lock_row(conn, user.phone, now)
        if counter.locked_until is not None:
            outcome = lockout.locked_error(counter.locked_until)
        else:
            current = conn.execute(sa.select(u.c.password_hash).where(u.c.id == user.id).with_for_update()).scalar_one()
            if not passwords.verify_password(current, body.old_password):
                # 原密码错也计入登录失败（同一手机号、同一口径），够 5 次就锁
                until = lockout.record_failure(conn, counter, now)
                outcome = (
                    lockout.locked_error(until)
                    if until
                    else ApiError(400, "wrong_password", "原密码不对", fields=["old_password"])
                )
            else:
                lockout.clear(conn, user.phone)
                conn.execute(
                    sa.update(u)
                    .where(u.c.id == user.id)
                    .values(password_hash=passwords.hash_password(body.new_password))
                )
                # 其他会话全部失效，当前这个保留；没用过的设置密码链接也作废（不然拿着旧重置链接还能改回去）
                sessions.delete_user_sessions(conn, user.id, keep=user.session_id)
                links.revoke_unused(conn, user.id, now)
    if outcome is not None:
        raise outcome
