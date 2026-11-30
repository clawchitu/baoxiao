"""登录失败锁定：同一手机号连续错 5 次锁 15 分钟（plan.md PR5）。

口径：
- 按手机号计（规范化成 11 位数字后），不存在的手机号也照样计，响应和存在的账号一样，不能借此试探账号是否存在。
- 「错」= 手机号不存在、密码错、还没设密码。停用账号输对密码不算错（也不清零），单独提示停用。
- 第 5 次错就锁，这一次直接返回 429 和解锁时间；锁定期间不管密码对不对都返回 429，也不再累计、不延长锁定。
- 锁定到期后的下一次登录从 0 重新计；登录成功清零。
- 同一手机号的并发登录用行锁串行，计数不会少算。
- 「我的 → 修改密码」里原密码输错也记在同一个计数上（拿到别人没退出的手机也不能借改密码无限试原密码）；
  锁定期间改密码同样 429。
"""

from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from .. import clock, db
from ..errors import ApiError

MAX_FAILURES = 5
LOCK_FOR = dt.timedelta(minutes=15)

t = db.login_failures


def lock_row(conn: sa.Connection, phone: str, now: dt.datetime) -> sa.Row:
    """取（没有就建）这个手机号的计数行并加行锁，直到事务结束。"""
    conn.execute(insert(t).values(phone=phone, failed_count=0, updated_at=now).on_conflict_do_nothing())
    row = conn.execute(sa.select(t).where(t.c.phone == phone).with_for_update()).one()
    if row.locked_until is not None and row.locked_until <= now:
        # 锁定到期：从 0 重新计
        conn.execute(sa.update(t).where(t.c.phone == phone).values(failed_count=0, locked_until=None, updated_at=now))
        row = conn.execute(sa.select(t).where(t.c.phone == phone)).one()
    return row


def record_failure(conn: sa.Connection, row: sa.Row, now: dt.datetime) -> dt.datetime | None:
    """记一次失败；够 5 次就锁，返回解锁时间。"""
    count = row.failed_count + 1
    locked_until = now + LOCK_FOR if count >= MAX_FAILURES else None
    conn.execute(
        sa.update(t).where(t.c.phone == row.phone).values(failed_count=count, locked_until=locked_until, updated_at=now)
    )
    return locked_until


def clear(conn: sa.Connection, phone: str) -> None:
    conn.execute(sa.delete(t).where(t.c.phone == phone))


def locked_error(until: dt.datetime) -> ApiError:
    local = until.astimezone(clock.TZ)
    retry = max(1, int((until - clock.now()).total_seconds()))
    return ApiError(
        429,
        "locked",
        f"已锁定，{local:%H:%M} 后再试",
        headers={"Retry-After": str(retry)},
        locked_until=local.isoformat(),
    )
