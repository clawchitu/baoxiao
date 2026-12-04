"""记账：一次「记一笔」一行，4 个金额（design.md 第 3 节 entries；第 8 节第 7、8 条）。

- 新增用客户端生成的 uuid 作 id（plan.md L6-11）：同一个 id 重复提交返回已有的那条，不新增（断网重试不会记两笔）。
- 出差记账挂自己的行程（别人的、不存在的一律 404）；日期不限在行程内（L6-9，前端只提示）。
- 金额：字符串进来，Decimal 校验（≥ 0、最多两位小数），numeric(12,2) 存，字符串出去。
  可以全空（先记后补，黄总 12/1 反馈）：四项都是 0 的一笔是「待补」（`pending`），不进结算和统计。
- 带 car_trip_id 的是车补生成的过路费记账（PR9）：这里只读，改和删返回 409「请回车补页修改」。附件照常能加（L4）。
- 金额模式（PR-N，黄总 12/1）：新前端建记账带 amount_mode=attachments，四项金额由服务端按附件汇总
  （ledger.recompute_amounts），请求体里的 amt_* 一律忽略；不带（旧前端、过路费）是 manual，照旧手填。建好后不能改模式。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from .. import clock, db, ledger, storage
from ..auth.sessions import Me
from ..errors import ApiError, not_found
from ..schemas import Str

router = APIRouter(prefix="/api/entries")
e, t, a = db.entries, db.trips, db.attachments
tomb = db.entry_tombstones


def car_toll_locked() -> ApiError:
    return ApiError(409, "car_toll", "这笔是车补的过路费，请回车补页修改")


class EntryFields(BaseModel):
    mode: Literal["trip", "local"]
    trip_id: Str(64) | None = None
    client: Str(200) | None = None
    date: dt.date
    amt_transport: Str(32) = ""
    amt_lodging: Str(32) = ""
    amt_entertain: Str(32) = ""
    amt_office: Str(32) = ""
    description: Str(500) = ""


class EntryCreate(EntryFields):
    id: uuid.UUID
    amount_mode: Literal["manual", "attachments"] = "manual"


def _clean(conn: sa.Connection, user_id: uuid.UUID, body: EntryFields, amount_mode: str) -> dict:
    values: dict = {"mode": body.mode, "date": ledger.check_date("date", "日期", body.date)}
    if body.mode == "trip":
        if not body.trip_id:
            raise ApiError(422, "invalid", "请选行程", fields=["trip_id"])
        # 先对行程加 KEY SHARE 锁（加锁顺序：行程 → 记账），同时删行程的会等这边提交，不会撞外键 500
        trip = ledger.get_trip(conn, user_id, ledger.parse_id(body.trip_id), lock="key_share")
        values.update(trip_id=trip.id, client=None)
    else:
        values.update(
            trip_id=None,
            client=ledger.clean_text("client", "客户", body.client or "", ledger.CLIENT_MAX, required=True),
        )
    # 按附件汇总的记账：金额只由附件来（建的时候还没有附件，就是 0），请求体里的金额不看
    if amount_mode == "manual":
        values.update({f: ledger.parse_amount(f, getattr(body, f)) for f in ledger.AMOUNT_FIELDS})
    values["description"] = ledger.clean_text(
        "description", "摘要", body.description, ledger.DESCRIPTION_MAX, required=False
    )
    return values


def _one_json(conn: sa.Connection, user_id: uuid.UUID, row) -> dict:
    counts = ledger.attachment_counts(conn, user_id, [row.id])
    trip = ledger.get_trip(conn, user_id, row.trip_id) if row.trip_id else None
    return ledger.entry_json(row, counts.get(row.id, (0, 0)), trip)


def _get(conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID, *, lock: bool = False):
    q = sa.select(e).where(e.c.user_id == user_id, e.c.id == entry_id)
    if lock:
        q = q.with_for_update()
    row = conn.execute(q).first()
    if row is None:
        raise not_found()
    return row


@router.get("")
def list_entries(user: Me, month: str | None = None, trip_id: str | None = None) -> dict:
    """按月（默认本月）或按行程列记账，分成「出差（按行程）」和「本地（按客户 + 日期）」两类组。

    每组和全部的小计由服务端算。"""
    where = [e.c.user_id == user.id]
    if trip_id is not None:
        tid = ledger.parse_id(trip_id)
        where.append(e.c.trip_id == tid)
        month_v = None
    else:
        month_v = ledger.parse_month(month, clock.today())
        start, end = ledger.month_bounds(month_v)
        where += [e.c.date >= start, e.c.date < end]
    with db.tx() as conn:
        if trip_id is not None:
            ledger.get_trip(conn, user.id, tid)
        rows = conn.execute(sa.select(e).where(*where).order_by(e.c.date, e.c.created_at, e.c.id)).all()
        counts = ledger.attachment_counts(conn, user.id, [x.id for x in rows])
        trip_ids = {x.trip_id for x in rows if x.trip_id}
        trips = (
            {x.id: x for x in conn.execute(sa.select(t).where(t.c.user_id == user.id, t.c.id.in_(trip_ids))).all()}
            if trip_ids
            else {}
        )
    trip_groups: dict = {}
    local_groups: dict = {}
    for x in rows:
        if x.trip_id:
            trip_groups.setdefault(x.trip_id, []).append(x)
        else:
            local_groups.setdefault((x.client, x.date), []).append(x)
    return {
        "month": month_v,
        "trip_groups": [
            {
                "trip": ledger.trip_json(trips[tid_]),
                "totals": ledger.totals_json(group, counts),
                "entries": [ledger.entry_json(x, counts.get(x.id, (0, 0)), trips[tid_]) for x in group],
            }
            for tid_, group in trip_groups.items()
        ],
        "local_groups": [
            {
                "client": client,
                "date": d.isoformat(),
                "totals": ledger.totals_json(group, counts),
                "entries": [ledger.entry_json(x, counts.get(x.id, (0, 0))) for x in group],
            }
            for (client, d), group in local_groups.items()
        ],
        "totals": ledger.totals_json(rows, counts),
    }


@router.post("", status_code=201)
def create_entry(body: EntryCreate, user: Me, response: Response) -> dict:
    """判重按 (user_id, id)：自己重复提交返回已有那条；id 被别人的记账占着（只有故意拿别人的 id 才会）返回 409，
    不读、不改、不回显那一行。这个 id 自己删过（取消标记，见 delete_entry）：返回 409「已取消」，不再建。"""
    now = clock.now()
    with db.tx() as conn:
        _lock_id(conn, user.id, body.id)
        mine = conn.execute(sa.select(e).where(e.c.user_id == user.id, e.c.id == body.id)).first()
        if mine is None and _cancelled(conn, user.id, body.id):
            raise ApiError(409, "cancelled", "这一笔已取消")
        if mine is None:
            values = _clean(conn, user.id, body, body.amount_mode)
            row = conn.execute(
                insert(e)
                .values(
                    id=body.id, user_id=user.id, created_at=now, updated_at=now, amount_mode=body.amount_mode, **values
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(e)
            ).first()
            if row is not None:
                return _one_json(conn, user.id, row)
            # 主键已被占：要么是自己并发的同一次重试抢先插进去了，要么是别人的
            mine = conn.execute(sa.select(e).where(e.c.user_id == user.id, e.c.id == body.id)).first()
            if mine is None:
                raise ApiError(409, "id_conflict", "记账编号冲突，请刷新页面后重记")
        response.status_code = 200
        return _one_json(conn, user.id, mine)


@router.get("/{entry_id}")
def get_entry(entry_id: str, user: Me) -> dict:
    """一笔记账和它的附件列表（点进一笔才加载附件，plan.md O7）。"""
    eid = ledger.parse_id(entry_id)
    with db.tx() as conn:
        row = _get(conn, user.id, eid)
        js = _one_json(conn, user.id, row)
        atts = conn.execute(
            sa.select(a).where(a.c.user_id == user.id, a.c.entry_id == eid).order_by(a.c.created_at, a.c.id)
        ).all()
    return {**js, "attachments": [ledger.attachment_json(x) for x in atts]}


@router.put("/{entry_id}")
def update_entry(entry_id: str, body: EntryFields, user: Me) -> dict:
    eid = ledger.parse_id(entry_id)
    with db.tx() as conn:
        # 先确认是自己的、不是过路费（不加锁），再按「行程 → 记账」的顺序加锁
        current = _get(conn, user.id, eid)
        if current.car_trip_id is not None:
            raise car_toll_locked()
        values = _clean(conn, user.id, body, current.amount_mode)
        if _get(conn, user.id, eid, lock=True).car_trip_id is not None:
            raise car_toll_locked()
        row = conn.execute(
            sa.update(e)
            .where(e.c.user_id == user.id, e.c.id == eid)
            .values(updated_at=clock.now(), **values)
            .returning(e)
        ).one()
        return _one_json(conn, user.id, row)


class UploadsOpen(BaseModel):
    count: int


UPLOADS_OPEN_MAX = 200


@router.put("/{entry_id}/uploads-open")
def set_uploads_open(entry_id: str, body: UploadsOpen, user: Me) -> dict:
    """客户端声明这一笔还有几张附件没传完（PR-N Codex 第 1 轮必须修 1）：> 0 时这一笔算待补「附件没传完」，
    结算、首页和行程页合计都不算它，不会只按传上的一部分进报销单。开始传之前声明要传的张数，每真插入一张服务端减 1；
    传完、或用户确认放弃没传上的那几张（先删掉）之后清 0。是设定值不是增减：重试同一个请求结果一样。
    关掉页面没传完的，就一直是待补，点进去能看到、补传或删掉。过路费记账也能加附件，一样用。"""
    eid = ledger.parse_id(entry_id)
    if not 0 <= body.count <= UPLOADS_OPEN_MAX:
        raise ApiError(422, "invalid", "附件张数不对", fields=["count"])
    with db.tx() as conn:
        _get(conn, user.id, eid, lock=True)
        row = conn.execute(
            sa.update(e).where(e.c.user_id == user.id, e.c.id == eid).values(uploads_open=body.count).returning(e)
        ).one()
        return _one_json(conn, user.id, row)


@router.delete("/{entry_id}", status_code=204)
def delete_entry(entry_id: str, user: Me) -> None:
    """连同附件一起删（外键级联）；提交之后再删附件文件。
    不管这笔在不在，都记下取消标记 (user_id, id)：建记账的请求晚到（「不要」的删除先到了）也建不出来，
    重试也不会把删掉的那笔建回来（PR-M Codex 第 3 轮必须修）。这笔不在照旧返回 404。"""
    eid = ledger.parse_id(entry_id)
    with db.tx() as conn:
        _lock_id(conn, user.id, eid)
        row = conn.execute(sa.select(e).where(e.c.user_id == user.id, e.c.id == eid).with_for_update()).first()
        if row is not None and row.car_trip_id is not None:
            raise car_toll_locked()
        conn.execute(insert(tomb).values(user_id=user.id, id=eid, created_at=clock.now()).on_conflict_do_nothing())
        keys = []
        if row is not None:
            keys = list(
                conn.execute(sa.select(a.c.storage_key).where(a.c.user_id == user.id, a.c.entry_id == eid)).scalars()
            )
            conn.execute(sa.delete(e).where(e.c.user_id == user.id, e.c.id == eid))
    if row is None:
        raise not_found()
    storage.remove_files(keys)


def _lock_id(conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID) -> None:
    """同一个记账 id 的建和删排队（事务级 advisory lock，提交或回滚时放开）：删除和晚到的建记账不会交错。"""
    d = hashlib.sha256(f"entry:{user_id}:{entry_id}".encode()).digest()
    conn.execute(sa.select(sa.func.pg_advisory_xact_lock(int.from_bytes(d[:8], "big", signed=True))))


def _cancelled(conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID) -> bool:
    q = sa.select(tomb.c.id).where(tomb.c.user_id == user_id, tomb.c.id == entry_id)
    return conn.execute(q).first() is not None
