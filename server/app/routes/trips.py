"""出差行程：增删改查、删除前预览会连带删掉什么（plan.md L6-6、D7；design.md 第 8 节第 1、19 条）。

所有查询都带 user_id；别人的行程、不合法的 id 一律 404。
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from .. import clock, db, ledger, storage
from ..auth.sessions import Me
from ..errors import ApiError
from ..schemas import Str

router = APIRouter(prefix="/api/trips")
t, e, a, ct = db.trips, db.entries, db.attachments, db.car_trips


class TripIn(BaseModel):
    region: Str(200)
    start_date: dt.date
    # 留空 = 出发日（当天往返）
    end_date: dt.date | None = None
    # 选填的行程摘要（PR-U）：导出时写在这个行程第一行的摘要格。改行程时不带 = 不变（旧页面改日期不会把它清掉），
    # 新建时不带 = 空
    summary: Str(500) | None = None


def _clean(body: TripIn) -> dict:
    region = ledger.clean_text("region", "出差地点", body.region, ledger.REGION_MAX, required=True)
    start = ledger.check_date("start_date", "出发日期", body.start_date)
    end = ledger.check_date("end_date", "返回日期", body.end_date) if body.end_date is not None else start
    if end < start:
        raise ApiError(422, "invalid", "返回日期不能早于出发日期", fields=["end_date"])
    values = {"region": region, "start_date": start, "end_date": end}
    if body.summary is not None:
        values["summary"] = ledger.clean_text("summary", "摘要", body.summary, ledger.DESCRIPTION_MAX, required=False)
    return values


def _with_totals(conn: sa.Connection, user_id: uuid.UUID, trips: list) -> list[dict]:
    """行程列表的每一项：行程本身 + 记账笔数、费用合计、发票凭证张数、含补贴的合计。"""
    ids = [x.id for x in trips]
    ents = conn.execute(sa.select(e).where(e.c.user_id == user_id, e.c.trip_id.in_(ids))).all() if ids else []
    counts = ledger.attachment_counts(conn, user_id, [x.id for x in ents])
    by_trip: dict = {}
    for x in ents:
        by_trip.setdefault(x.trip_id, []).append(x)
    out = []
    for tr in trips:
        js = ledger.trip_json(tr)
        group = by_trip.get(tr.id, [])
        totals = ledger.totals_json(group, counts)
        out.append(
            {
                **js,
                "entry_count": len(group),
                "totals": {**totals, "subsidy": js["subsidy"], "total": _plus(totals["expense"], js["subsidy"])},
            }
        )
    return out


def _plus(x: str, y: str) -> str:
    return ledger.money_str(Decimal(x) + Decimal(y))


@router.get("")
def list_trips(user: Me) -> dict:
    with db.tx() as conn:
        rows = conn.execute(
            sa.select(t).where(t.c.user_id == user.id).order_by(t.c.start_date.desc(), t.c.created_at.desc())
        ).all()
        return {"trips": _with_totals(conn, user.id, rows)}


class TripCreate(TripIn):
    # 客户端生成的 id：响应丢了再点一次「保存」不会多出一个行程（多出来的同月过夜行程会多算一份补贴）
    id: uuid.UUID


@router.post("", status_code=201)
def create_trip(body: TripCreate, user: Me, response: Response) -> dict:
    """判重按 (user_id, id)，和记账一样：自己重复提交返回已有那条（内容以已有的为准，前端发现不一样再 PUT）；
    id 被别人的行程占着返回 409，不读、不改、不回显那一行。"""
    values = _clean(body)
    now = clock.now()
    with db.tx() as conn:
        mine = conn.execute(sa.select(t).where(t.c.user_id == user.id, t.c.id == body.id)).first()
        if mine is None:
            row = conn.execute(
                insert(t)
                .values(id=body.id, user_id=user.id, created_at=now, updated_at=now, **values)
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(t)
            ).first()
            if row is not None:
                return ledger.trip_json(row)
            mine = conn.execute(sa.select(t).where(t.c.user_id == user.id, t.c.id == body.id)).first()
            if mine is None:
                raise ApiError(409, "id_conflict", "行程编号冲突，请刷新页面后重建")
    response.status_code = 200
    return ledger.trip_json(mine)


@router.get("/{trip_id}")
def get_trip(trip_id: str, user: Me) -> dict:
    """行程详情：行程、按天列的记账（每天的小计由服务端算）、四类小计、含补贴的合计。"""
    tid = ledger.parse_id(trip_id)
    with db.tx() as conn:
        tr = ledger.get_trip(conn, user.id, tid)
        ents = conn.execute(
            sa.select(e).where(e.c.user_id == user.id, e.c.trip_id == tid).order_by(e.c.date, e.c.created_at, e.c.id)
        ).all()
        counts = ledger.attachment_counts(conn, user.id, [x.id for x in ents])
    days: dict[dt.date, list] = {}
    for x in ents:
        days.setdefault(x.date, []).append(x)
    js = ledger.trip_json(tr)
    totals = ledger.totals_json(ents, counts)
    return {
        "trip": js,
        "days": [
            {
                "date": d.isoformat(),
                "in_trip": tr.start_date <= d <= tr.end_date,
                "totals": ledger.totals_json(group, counts),
                "entries": [ledger.entry_json(x, counts.get(x.id, (0, 0)), tr) for x in group],
            }
            for d, group in days.items()
        ],
        "totals": {**totals, "subsidy": js["subsidy"], "total": _plus(totals["expense"], js["subsidy"])},
    }


@router.put("/{trip_id}")
def update_trip(trip_id: str, body: TripIn, user: Me) -> dict:
    tid = ledger.parse_id(trip_id)
    values = _clean(body)
    with db.tx() as conn:
        ledger.get_trip(conn, user.id, tid, lock="no_key_update")
        row = conn.execute(
            sa.update(t)
            .where(t.c.user_id == user.id, t.c.id == tid)
            .values(updated_at=clock.now(), **values)
            .returning(t)
        ).one()
    return ledger.trip_json(row)


def _cascade(conn: sa.Connection, user_id: uuid.UUID, tid: uuid.UUID, *, lock: bool = False) -> tuple[dict, list[str]]:
    """删掉这个行程会连带删掉的：记账（挂在行程上的，以及它下面车补生成的过路费记账）、这些记账和车补的附件、车补。

    lock：先锁住这些车补和记账，同时进行的上传（插附件要对记账加 KEY SHARE 锁）会等删除提交后因外键失败，
    不会在收集完文件位置之后又挂上一个新附件、留下孤儿文件。
    """
    car_ids = sa.select(ct.c.id).where(ct.c.user_id == user_id, ct.c.trip_id == tid)
    entry_where = sa.and_(e.c.user_id == user_id, sa.or_(e.c.trip_id == tid, e.c.car_trip_id.in_(car_ids)))
    if lock:
        conn.execute(
            sa.select(ct.c.id).where(ct.c.user_id == user_id, ct.c.trip_id == tid).order_by(ct.c.id).with_for_update()
        ).all()
        conn.execute(sa.select(e.c.id).where(entry_where).order_by(e.c.id).with_for_update()).all()
    entry_ids = sa.select(e.c.id).where(entry_where)
    att_where = sa.and_(a.c.user_id == user_id, sa.or_(a.c.entry_id.in_(entry_ids), a.c.car_trip_id.in_(car_ids)))
    counts = {
        "entries": conn.execute(sa.select(sa.func.count()).select_from(e).where(entry_where)).scalar_one(),
        "attachments": conn.execute(sa.select(sa.func.count()).select_from(a).where(att_where)).scalar_one(),
        "car_trips": conn.execute(
            sa.select(sa.func.count()).select_from(ct).where(ct.c.user_id == user_id, ct.c.trip_id == tid)
        ).scalar_one(),
    }
    keys = list(conn.execute(sa.select(a.c.storage_key).where(att_where)).scalars())
    return counts, keys


@router.get("/{trip_id}/delete-preview")
def delete_preview(trip_id: str, user: Me) -> dict:
    tid = ledger.parse_id(trip_id)
    with db.tx() as conn:
        ledger.get_trip(conn, user.id, tid)
        counts, _ = _cascade(conn, user.id, tid)
    return counts


@router.delete("/{trip_id}")
def delete_trip(trip_id: str, user: Me) -> dict:
    """连同记账、附件、车补一起删（数据库组合外键级联）；提交之后再删附件文件。"""
    tid = ledger.parse_id(trip_id)
    with db.tx() as conn:
        ledger.get_trip(conn, user.id, tid, lock="update")
        counts, keys = _cascade(conn, user.id, tid, lock=True)
        conn.execute(sa.delete(t).where(t.c.user_id == user.id, t.c.id == tid))
    storage.remove_files(keys)
    return {"deleted": counts}
