"""全局设置：车补标准（「我的 → 车补标准」，design.md 第 3 节 settings；plan.md L6-13）。

所有人能看（记车补时显示「公里 × 标准 = 金额」），只有管理员能改（普通用户 403）。改了以后预览、新算的金额都用新标准；
已生成的结算存档里存的是当时的标准，不动（PR-D）。
"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from .. import car, clock, db
from ..auth.sessions import Admin, Me
from ..schemas import Str

router = APIRouter(prefix="/api/settings")


def _json(conn: sa.Connection) -> dict:
    s = db.settings
    row = conn.execute(sa.select(s).where(s.c.key == car.RATE_KEY)).first()
    return {
        "rate": car.plain(car.get_rate(conn)),
        "updated_at": row.updated_at.isoformat() if row is not None else None,
    }


@router.get("/car-rate")
def get_car_rate(user: Me) -> dict:
    with db.tx() as conn:
        return _json(conn)


class RateIn(BaseModel):
    rate: Str(32)


@router.put("/car-rate")
def put_car_rate(body: RateIn, user: Admin) -> dict:
    rate = car.parse_rate(body.rate)
    s = db.settings
    with db.tx() as conn:
        values = {"value": car.plain(rate), "updated_by": user.id, "updated_at": clock.now()}
        conn.execute(
            insert(s).values(key=car.RATE_KEY, **values).on_conflict_do_update(index_elements=["key"], set_=values)
        )
        return _json(conn)
