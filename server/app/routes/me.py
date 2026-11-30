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
from ..users import HEADER_LIMITS, lock_user, me_json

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
    for _ in range(2):
        now = clock.now()
        # ① 事务外：看锁定、取当前哈希，在事务外算 argon2（校验原密码、算新密码的哈希）
        with db.tx() as conn:
            until = lockout.current_lock(conn, user.phone, now)
            seen_hash = conn.execute(sa.select(u.c.password_hash).where(u.c.id == user.id)).scalar_one()
        if until is not None:
            raise lockout.locked_error(until)
        ok = passwords.verify_password(seen_hash, body.old_password)
        new_hash = passwords.hash_password(body.new_password) if ok else None
        # ② 事务里按顺序加锁：login_failures → users → password_links → sessions
        outcome: ApiError | None = None
        stale = False
        with db.tx() as conn:
            counter = lockout.lock_row(conn, user.phone, now)
            if counter.locked_until is not None:
                outcome = lockout.locked_error(counter.locked_until)
            else:
                row = lock_user(conn, user_id=user.id)
                if row.password_hash != seen_hash:
                    stale = True  # 别处刚改过口令：按新的哈希重来一次
                elif not ok:
                    # 原密码错也计入登录失败（同一手机号、同一口径），够 5 次就锁
                    until = lockout.record_failure(conn, counter, now)
                    outcome = (
                        lockout.locked_error(until)
                        if until
                        else ApiError(400, "wrong_password", "原密码不对", fields=["old_password"])
                    )
                else:
                    lockout.clear(conn, user.phone)
                    conn.execute(sa.update(u).where(u.c.id == user.id).values(password_hash=new_hash))
                    # 没用过的设置密码链接作废（不然拿着旧重置链接还能改回去）；其他会话全部失效，当前这个保留
                    links.revoke_unused(conn, user.id, now)
                    sessions.delete_user_sessions(conn, user.id, keep=user.session_id)
        if stale:
            continue
        if outcome is not None:
            raise outcome
        return
    raise ApiError(409, "conflict", "密码刚被改过，请重新登录后再试")
