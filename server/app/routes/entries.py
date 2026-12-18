"""记账：一次「记一笔」一行，4 个金额（design.md 第 3 节 entries；第 8 节第 7、8 条）。

- 新增用客户端生成的 uuid 作 id（plan.md L6-11）：同一个 id 重复提交返回已有的那条，不新增（断网重试不会记两笔）。
- 出差记账挂自己的行程（别人的、不存在的一律 404）；日期不限在行程内（L6-9，前端只提示）。
- 金额：字符串进来，Decimal 校验（≥ 0、最多两位小数），numeric(12,2) 存，字符串出去。
  可以全空（先记后补，黄总 12/1 反馈）：四项都是 0 的一笔是「待补」（`pending`），不进结算和统计。
- 带 car_trip_id 的是车补生成的过路费记账（PR9）：这里只读，改和删返回 409「请回车补页修改」。附件照常能加（L4）。
- 金额模式（PR-N，黄总 12/1）：新前端建记账带 amount_mode=attachments，四项金额由服务端按附件汇总
  （ledger.recompute_amounts），请求体里的 amt_* 一律忽略；不带（旧前端、过路费）是 manual，照旧手填。
- 「自动计算」开关（PR-P，黄总 12/5）：PUT 带 amount_mode 可以切换（过路费不能切）。切到 manual 按请求体里的四项存
  （前端先填上按票汇总的数），票照样计张数、查重、打包，没金额的票不让这一笔待补；切回 attachments 在同一个事务里
  按每张票重算。附件的类别和金额两种模式下都留着。
  PUT 还要带 base_mode = 页面打开（或上次存好）时看到的模式（PR #20 Codex 第 2 轮）：锁住之后和库里的不一样，
  说明这一笔刚在别处切过，返回 409、什么都不写（不然别处刚手填的四项会被这边的空框清零）。四项金额只在请求明确是
  manual、而且 base 对得上时才写。旧前端不带 base_mode，带的 amount_mode 就是它打开时看到的模式，当 base 用；
  两个都不带（更老的客户端、脚本）：库里是手填的返回 409，不按空框清零。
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
from . import attachments as atts

router = APIRouter(prefix="/api/entries")
e, t, a = db.entries, db.trips, db.attachments
tomb = db.entry_tombstones


def car_toll_locked() -> ApiError:
    return ApiError(409, "car_toll", "这笔是车补的过路费，请回车补页修改")


def mode_changed() -> ApiError:
    return ApiError(409, "mode_changed", "这一笔刚在别处改过，请刷新后再改")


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
    # 这次要传的附件（PR-N Codex 第 2 轮）：和记账同一个事务登记成 uploading 行，文件传上来之前这一笔是待补
    planned_attachments: list[atts.Planned] = []
    # 改一笔时：不带 = 不变；带了就切换（「自动计算」开关，PR-P）
    amount_mode: Literal["manual", "attachments"] | None = None
    # 改一笔时：这个页面打开（或上次存好）时看到的模式，和锁住后库里的不一样就 409（PR #20 Codex 第 2 轮）
    base_mode: Literal["manual", "attachments"] | None = None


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
        values.update(_manual_amounts(conn, user_id, body))
    values["description"] = ledger.clean_text(
        "description", "摘要", body.description, ledger.DESCRIPTION_MAX, required=False
    )
    return values


def _manual_amounts(conn: sa.Connection, user_id: uuid.UUID, body: EntryFields) -> dict:
    return {
        f: ledger.parse_amount(f, getattr(body, f), ledger.amount_label(conn, user_id, f, body.date))
        for f in ledger.AMOUNT_FIELDS
    }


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
        atts.lock_planned(conn, user.id, [x.id for x in body.planned_attachments])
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
                atts.plan(conn, user.id, row, body.planned_attachments)
                return _one_json(conn, user.id, _get(conn, user.id, body.id))
            # 主键已被占：要么是自己并发的同一次重试抢先插进去了，要么是别人的
            mine = conn.execute(sa.select(e).where(e.c.user_id == user.id, e.c.id == body.id)).first()
            if mine is None:
                raise ApiError(409, "id_conflict", "记账编号冲突，请刷新页面后重记")
        response.status_code = 200
        if body.planned_attachments:
            # 重试（上次其实建上了）：登记照样做，已登记的不重复
            atts.plan(conn, user.id, _get(conn, user.id, body.id, lock=True), body.planned_attachments)
            mine = _get(conn, user.id, body.id)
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
        atts.lock_planned(conn, user.id, [x.id for x in body.planned_attachments])
        # 先确认是自己的、不是过路费（不加锁），再按「行程 → 记账」的顺序加锁
        current = _get(conn, user.id, eid)
        if current.car_trip_id is not None:
            raise car_toll_locked()
        # 行程、客户、日期、摘要先校验（行程的锁在记账之前拿：加锁顺序 行程 → 记账）
        values = _clean(conn, user.id, body, "attachments")
        locked = _get(conn, user.id, eid, lock=True)
        if locked.car_trip_id is not None:
            raise car_toll_locked()
        # 模式按锁住之后的这一行定（PR #20 Codex 第 1、2 轮）：请求是按哪个模式填的（base），
        # 和库里的对不上就什么都不写。不然别处刚切成手填、填好的四项，会被这边按自动模式发来的空框清零
        base = body.base_mode or body.amount_mode
        if base is None and locked.amount_mode == "manual":
            # 不知道是按什么填的：手填的金额不能拿空框覆盖
            raise mode_changed()
        if base is not None and base != locked.amount_mode:
            raise mode_changed()
        mode = body.amount_mode or locked.amount_mode
        if mode == "manual" and body.amount_mode == "manual":
            values.update(_manual_amounts(conn, user.id, body))
            # 手填：待补只看四个框（和没传完的附件），没金额的票不算（PR-P）
            values["unpriced_count"] = 0
        row = conn.execute(
            sa.update(e)
            .where(e.c.user_id == user.id, e.c.id == eid)
            .values(updated_at=clock.now(), amount_mode=mode, **values)
            .returning(e)
        ).one()
        if body.planned_attachments:
            atts.plan(conn, user.id, row, body.planned_attachments)
        elif mode == "attachments" and locked.amount_mode != mode:
            # 手填 → 自动：同一个事务里按每张票重算（记账已锁着，加锁顺序 entries → attachments 不变）
            ledger.recompute_amounts(conn, user.id, eid)
        return _one_json(conn, user.id, _get(conn, user.id, eid))


class PlanBody(BaseModel):
    items: list[atts.Planned]


@router.post("/{entry_id}/planned-attachments")
def plan_attachments(entry_id: str, body: PlanBody, user: Me) -> dict:
    """改一笔时选了新文件：开始传之前先登记（PR-N Codex 第 2 轮）。这一笔马上算待补「附件没传完」，直到文件传上来。
    重试安全：已登记的 id 什么都不做。过路费记账也能加附件，一样登记。"""
    eid = ledger.parse_id(entry_id)
    with db.tx() as conn:
        atts.lock_planned(conn, user.id, [x.id for x in body.items])
        entry = _get(conn, user.id, eid, lock=True)
        atts.plan(conn, user.id, entry, body.items)
        return _one_json(conn, user.id, _get(conn, user.id, eid))


class AbandonBody(BaseModel):
    # 不给 = 这一笔所有还没传完的（别的标签页、上次关掉页面留下的）
    ids: list[uuid.UUID] | None = None


@router.post("/{entry_id}/abandon-uploads")
def abandon_uploads(entry_id: str, body: AbandonBody, user: Me) -> dict:
    """「先不传了」/「不传了，按已传上的算」：去掉这些附件、记取消标记、重算，一个请求一个事务。"""
    eid = ledger.parse_id(entry_id)
    if body.ids is not None and len(body.ids) > atts.PLAN_MAX:
        raise ApiError(422, "invalid", "太多了", fields=["ids"])
    with db.tx() as conn:
        _get(conn, user.id, eid)
        ids = body.ids
        if ids is None:
            ids_to_lock = conn.execute(
                sa.select(a.c.id).where(a.c.user_id == user.id, a.c.entry_id == eid, a.c.status == "uploading")
            ).scalars()
        else:
            ids_to_lock = ids
        atts.lock_planned(conn, user.id, list(ids_to_lock))
        _get(conn, user.id, eid, lock=True)
        keys = atts.abandon(conn, user.id, eid, ids)
        out = _one_json(conn, user.id, _get(conn, user.id, eid))
    storage.remove_files(keys)
    return out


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
