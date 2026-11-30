"""前端开关（`GET /api/config`）和高德算公里（`POST /api/amap/distance`，plan.md PR13、L6-1）。

用 POST：起点终点不进访问日志的查询串；写操作照常校验请求头和 Origin。
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from .. import amap, car
from ..auth.sessions import Me
from ..errors import ApiError
from ..schemas import Str

router = APIRouter(prefix="/api")


@router.get("/config")
def get_config(user: Me) -> dict:
    """前端用的开关。`amap`：服务端配了高德 Key 才显示「高德算」按钮（Key 本身不给前端）。"""
    return {"amap": amap.enabled()}


class DistanceIn(BaseModel):
    origin: Str(200)
    destination: Str(200)
    # 用户在候选里点选过的坐标（"经度,纬度"）；带了就不再查这一头的地理编码
    origin_location: Str(40) | None = None
    destination_location: Str(40) | None = None


def _side(field: str, label: str, text: str, location: str | None, deadline: float) -> tuple[dict | None, list]:
    """一头的地点：返回 (确定的 {name, location} 或 None, 需要用户点选的候选)。"""
    if location:
        if not amap.is_location(location):
            raise ApiError(422, "invalid", f"{label}的坐标不对", fields=[f"{field}_location"])
        return {"name": text, "location": location}, []
    found = amap.geocode(text, deadline)
    if not found:
        raise ApiError(422, "amap_not_found", f"高德没找到「{text}」，换个写法试试，或者手填公里数", fields=[field])
    if len(found) == 1:
        return found[0], []
    return None, found


@router.post("/amap/distance")
def distance(body: DistanceIn, user: Me) -> dict:
    if not amap.enabled():
        raise ApiError(404, "amap_off", "没有开通高德算公里，请手填")
    origin = body.origin.strip()
    destination = body.destination.strip()
    if not origin or len(origin) > car.PLACE_MAX:
        raise ApiError(422, "invalid", "请填起点", fields=["origin"])
    if not destination or len(destination) > car.PLACE_MAX:
        raise ApiError(422, "invalid", "请填终点", fields=["destination"])
    deadline = amap.new_deadline()
    try:
        o, o_cands = _side("origin", "起点", origin, body.origin_location, deadline)
        d, d_cands = _side("destination", "终点", destination, body.destination_location, deadline)
        if o is None or d is None:
            return {
                "status": "choose",
                "origin": {"query": origin, "candidates": o_cands} if o is None else None,
                "destination": {"query": destination, "candidates": d_cands} if d is None else None,
            }
        meters = amap.driving_meters(o["location"], d["location"], deadline)
    except amap.AmapError as exc:
        raise ApiError(502, "amap_failed", exc.message) from None
    oneway = amap.oneway_km(meters)
    if oneway <= 0:
        raise ApiError(422, "amap_too_close", "起点和终点太近了，请手填公里数")
    return {
        "status": "ok",
        "origin": o,
        "destination": d,
        "meters": meters,
        "oneway_km": car.plain(oneway),
        "km_round_trip": car.plain(amap.billed_km(oneway, True)),
        "km_one_way": car.plain(amap.billed_km(oneway, False)),
    }
