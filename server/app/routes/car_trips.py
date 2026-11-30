"""车补记录：增删改查、过路费联动（plan.md PR9、L4、L5、L6-6、L6-7；design.md 5.1）。

- 新增用客户端生成的 uuid 作 id（同记账，plan.md L6-11）：同一个 id 重复提交返回已有的那条，不新增。
- 挂行程只能挂自己的（别人的、不存在的一律 404）；起止日期不限在行程内。
- 公里数手填最多一位小数；`amap_oneway_km` 是高德算出的单程公里（前端带回来）。来源由服务端判断（L6-1）：
  没带高德单程是 `manual`；带了且公里数等于按它算出的值（往返先乘 2 再四舍五入，单程直接四舍五入）是 `amap`，
  否则是 `amap_edited`。
- 过路费只存一份，存在记账上（L5）：在**同一个事务里**新增 / 修改 / 删除那条带 `car_trip_id` 的记账。
  交通费 = 过路费，日期 = 车补结束日（L6-7），摘要「过路费（车补）」；挂了行程就是该行程的出差记账，
  没挂就是本地记账，客户默认 = 终点。清空过路费删掉那条记账（连同它的附件）。
- 删除车补连带删过路费记账和它们的附件（外键级联），提交之后再删文件。

加锁顺序（app/db.py）：行程（KEY SHARE）→ 车补（FOR UPDATE）→ 过路费记账（FOR UPDATE）→ 附件。
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from .. import amap, car, clock, db, ledger, storage
from ..auth.sessions import Me
from ..errors import ApiError, not_found
from ..schemas import Str

router = APIRouter(prefix="/api/car-trips")
ct, e, a = db.car_trips, db.entries, db.attachments
ZERO = Decimal("0")


class CarTripFields(BaseModel):
    trip_id: Str(64) | None = None
    start_date: dt.date
    # 留空 = 开始日（单日）
    end_date: dt.date | None = None
    origin: Str(200)
    destination: Str(200)
    round_trip: bool = True
    km: Str(32)
    amap_oneway_km: Str(32) | None = None
    work_content: Str(200) = ""
    remark: Str(200) = ""
    # 过路费（可选）：空串或 0 = 没有过路费。必须带上：漏传不能当成「清空」把那笔过路费记账和发票删掉
    toll_amount: Str(32)
    # 没挂行程时过路费记成本地费用的客户；留空 = 终点
    toll_client: Str(200) | None = None


class CarTripCreate(CarTripFields):
    id: uuid.UUID


def _clean(conn: sa.Connection, user_id: uuid.UUID, body: CarTripFields) -> tuple[dict, dict | None]:
    """校验车补字段，返回 (车补的列, 过路费记账的列或 None)。挂行程时先对行程加 KEY SHARE 锁（行程 → 车补）。"""
    start = ledger.check_date("start_date", "开始日期", body.start_date)
    end = ledger.check_date("end_date", "结束日期", body.end_date) if body.end_date is not None else start
    if end < start:
        raise ApiError(422, "invalid", "结束日期不能早于开始日期", fields=["end_date"])
    trip_id = None
    if body.trip_id:
        trip_id = ledger.get_trip(conn, user_id, ledger.parse_id(body.trip_id), lock="key_share").id
    origin = ledger.clean_text("origin", "起点", body.origin, car.PLACE_MAX, required=True)
    destination = ledger.clean_text("destination", "终点", body.destination, car.PLACE_MAX, required=True)
    km = car.parse_km(body.km)
    oneway = None
    source = "manual"
    if body.amap_oneway_km is not None and body.amap_oneway_km.strip() != "":
        oneway = car.parse_km(body.amap_oneway_km, "amap_oneway_km")
        source = "amap" if km == amap.billed_km(oneway, body.round_trip) else "amap_edited"
    values = {
        "trip_id": trip_id,
        "start_date": start,
        "end_date": end,
        "origin": origin,
        "destination": destination,
        "round_trip": body.round_trip,
        "km": km,
        "km_source": source,
        "amap_oneway_km": oneway,
        "work_content": ledger.clean_text("work_content", "工作内容", body.work_content, car.WORK_MAX, required=True),
        "remark": ledger.clean_text("remark", "其他说明", body.remark, car.REMARK_MAX, required=False),
    }
    toll = ledger.parse_amount("toll_amount", body.toll_amount, "过路费")
    if toll == 0:
        return values, None
    toll_values = {
        "date": end,
        "amt_transport": toll,
        "amt_lodging": ZERO,
        "amt_entertain": ZERO,
        "amt_office": ZERO,
        "description": car.TOLL_DESCRIPTION,
    }
    if trip_id is not None:
        toll_values.update(mode="trip", trip_id=trip_id, client=None)
    else:
        client = (body.toll_client or "").strip() or destination
        toll_values.update(
            mode="local",
            trip_id=None,
            client=ledger.clean_text("toll_client", "过路费的客户", client, ledger.CLIENT_MAX, required=True),
        )
    return values, toll_values


def _toll_keys(conn: sa.Connection, user_id: uuid.UUID, entry_ids: list[uuid.UUID]) -> list[str]:
    if not entry_ids:
        return []
    return list(
        conn.execute(sa.select(a.c.storage_key).where(a.c.user_id == user_id, a.c.entry_id.in_(entry_ids))).scalars()
    )


def sync_toll(conn: sa.Connection, user_id: uuid.UUID, car_id: uuid.UUID, toll: dict | None) -> list[str]:
    """让这条车补的过路费记账和 `toll` 一致：有就新增或修改，没有就删掉（连同附件）。

    在调用方的事务里执行（和车补本身同一个事务）；返回要在提交后删掉的附件文件位置。"""
    now = clock.now()
    existing = conn.execute(
        sa.select(e).where(e.c.user_id == user_id, e.c.car_trip_id == car_id).order_by(e.c.id).with_for_update()
    ).all()
    if toll is None:
        ids = [x.id for x in existing]
        keys = _toll_keys(conn, user_id, ids)
        if ids:
            conn.execute(sa.delete(e).where(e.c.user_id == user_id, e.c.id.in_(ids)))
        return keys
    if existing:
        keep, extra = existing[0], [x.id for x in existing[1:]]
        conn.execute(sa.update(e).where(e.c.user_id == user_id, e.c.id == keep.id).values(updated_at=now, **toll))
        keys = _toll_keys(conn, user_id, extra)
        if extra:
            conn.execute(sa.delete(e).where(e.c.user_id == user_id, e.c.id.in_(extra)))
        return keys
    conn.execute(
        sa.insert(e).values(
            id=uuid.uuid4(), user_id=user_id, car_trip_id=car_id, created_at=now, updated_at=now, **toll
        )
    )
    return []


def _get(conn: sa.Connection, user_id: uuid.UUID, car_id: uuid.UUID, *, lock: bool = False):
    q = sa.select(ct).where(ct.c.user_id == user_id, ct.c.id == car_id)
    if lock:
        q = q.with_for_update()
    row = conn.execute(q).first()
    if row is None:
        raise not_found()
    return row


def _one_json(conn: sa.Connection, user_id: uuid.UUID, row) -> dict:
    return car.jsons(conn, user_id, [row], car.get_rate(conn))[0]


@router.get("")
def list_car_trips(user: Me, month: str | None = None) -> dict:
    """按月（默认本月）列车补，按结束日归属；带公里总计、当前标准、金额（对总数四舍五入到分）。"""
    month_v = ledger.parse_month(month, clock.today())
    with db.tx() as conn:
        rate = car.get_rate(conn)
        rows = car.month_car_trips(conn, user.id, month_v)
        items = car.jsons(conn, user.id, rows, rate)
    return {"month": month_v, "items": items, **car.month_totals(rows, rate)}


@router.post("", status_code=201)
def create_car_trip(body: CarTripCreate, user: Me, response: Response) -> dict:
    """判重按 (user_id, id)：自己重复提交返回已有那条；id 被别人占着返回 409，不读、不改、不回显那一行。"""
    now = clock.now()
    with db.tx() as conn:
        mine = conn.execute(sa.select(ct).where(ct.c.user_id == user.id, ct.c.id == body.id)).first()
        if mine is None:
            values, toll = _clean(conn, user.id, body)
            row = conn.execute(
                insert(ct)
                .values(id=body.id, user_id=user.id, created_at=now, updated_at=now, **values)
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(ct)
            ).first()
            if row is not None:
                sync_toll(conn, user.id, row.id, toll)
                return _one_json(conn, user.id, row)
            mine = conn.execute(sa.select(ct).where(ct.c.user_id == user.id, ct.c.id == body.id)).first()
            if mine is None:
                raise ApiError(409, "id_conflict", "车补编号冲突，请刷新页面后重记")
        response.status_code = 200
        return _one_json(conn, user.id, mine)


@router.get("/{car_id}")
def get_car_trip(car_id: str, user: Me) -> dict:
    """一条车补、它的导航截图、过路费记账（和发票张数）。"""
    cid = ledger.parse_id(car_id)
    with db.tx() as conn:
        row = _get(conn, user.id, cid)
        js = _one_json(conn, user.id, row)
        atts = conn.execute(
            sa.select(a).where(a.c.user_id == user.id, a.c.car_trip_id == cid).order_by(a.c.created_at, a.c.id)
        ).all()
    return {**js, "attachments": [ledger.attachment_json(x) for x in atts]}


@router.put("/{car_id}")
def update_car_trip(car_id: str, body: CarTripFields, user: Me) -> dict:
    cid = ledger.parse_id(car_id)
    with db.tx() as conn:
        # 先确认是自己的（不加锁），再按「行程 → 车补 → 记账」的顺序加锁
        _get(conn, user.id, cid)
        values, toll = _clean(conn, user.id, body)
        _get(conn, user.id, cid, lock=True)
        row = conn.execute(
            sa.update(ct)
            .where(ct.c.user_id == user.id, ct.c.id == cid)
            .values(updated_at=clock.now(), **values)
            .returning(ct)
        ).one()
        keys = sync_toll(conn, user.id, cid, toll)
        js = _one_json(conn, user.id, row)
    storage.remove_files(keys)
    return js


@router.delete("/{car_id}")
def delete_car_trip(car_id: str, user: Me) -> dict:
    """连同过路费记账、导航截图、过路费记账上的附件一起删（外键级联）；提交之后再删文件。"""
    cid = ledger.parse_id(car_id)
    with db.tx() as conn:
        _get(conn, user.id, cid, lock=True)
        tolls = conn.execute(
            sa.select(e.c.id).where(e.c.user_id == user.id, e.c.car_trip_id == cid).order_by(e.c.id).with_for_update()
        ).scalars()
        toll_ids = list(tolls)
        att_where = sa.and_(
            a.c.user_id == user.id,
            sa.or_(a.c.car_trip_id == cid, a.c.entry_id.in_(toll_ids) if toll_ids else sa.false()),
        )
        keys = list(conn.execute(sa.select(a.c.storage_key).where(att_where)).scalars())
        conn.execute(sa.delete(ct).where(ct.c.user_id == user.id, ct.c.id == cid))
    storage.remove_files(keys)
    return {"deleted": {"toll_entries": len(toll_ids), "attachments": len(keys)}}
