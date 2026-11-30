"""高德算公里（plan.md PR13、L6-1；design.md 5.2）。

- Key 从环境变量 `AMAP_KEY` 读（Web 服务类型），只在服务端用：不回给前端、不进日志（打 URL 前先把 key 抹掉）。
  没配 Key 时 `enabled()` 为假，前端不显示「高德算」按钮（`GET /api/config`）。
- 流程：起点、终点各调一次地理编码（有多个候选时让用户点选）→ 驾车路径规划取 `distance`（米）。
- 整个流程最多 8 秒（每次请求的超时取剩下的时间），超时或出错一律「没算出来，请手填」。
- 舍入（L6-1）：单程公里保留一位小数；往返先乘 2 再四舍五入到整数（139.6 × 2 = 279.2 → 279），
  单程直接四舍五入（139.6 → 140）。
- 测试不真调高德：`_open` 换成读录好的响应（tests/fixtures/amap/）。
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode, urlsplit

GEO_URL = "https://restapi.amap.com/v3/geocode/geo"
DRIVING_URL = "https://restapi.amap.com/v3/direction/driving"
TIMEOUT = 8.0
MAX_BYTES = 2 * 1024 * 1024
MAX_CANDIDATES = 8
FAILED = "没算出来，请手填"

log = logging.getLogger("app.amap")

_LOCATION_RE = re.compile(r"^-?[0-9]{1,3}(\.[0-9]{1,8})?,-?[0-9]{1,2}(\.[0-9]{1,8})?$")
_KEY_RE = re.compile(r"((?:^|[?&])key=)[^&#\s]*")


class AmapError(Exception):
    """没算出来（超时、网络、高德返回错误、返回的东西看不懂）。message 是给用户看的话。"""

    def __init__(self, message: str = FAILED):
        super().__init__(message)
        self.message = message


def key() -> str:
    return os.environ.get("AMAP_KEY", "").strip()


def enabled() -> bool:
    return bool(key())


def redact(url: str) -> str:
    """日志里的 URL：key 换成 ***。"""
    return _KEY_RE.sub(r"\1***", url)


def is_location(v: str) -> bool:
    return bool(_LOCATION_RE.fullmatch(v))


def oneway_km(meters: int) -> Decimal:
    """高德的单程距离（米）→ 公里，保留一位小数（存进 amap_oneway_km）。"""
    return (Decimal(meters) / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def billed_km(oneway: Decimal, round_trip: bool) -> Decimal:
    """填进公里框的数：往返先乘 2 再四舍五入到整数；单程直接四舍五入（L6-1）。"""
    v = oneway * 2 if round_trip else oneway
    return v.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _clock() -> float:
    return time.monotonic()


def new_deadline() -> float:
    """整个流程（两次地理编码 + 一次驾车）最多 8 秒。"""
    return _clock() + TIMEOUT


_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="amap")
        return _pool


def _fetch(url: str, timeout: float, holder: dict) -> bytes:
    parts = urlsplit(url)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname, parts.port, timeout=timeout)
    holder["conn"] = conn
    try:
        conn.request("GET", f"{parts.path}?{parts.query}", headers={"User-Agent": "baoxiao/1"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"HTTP {resp.status}")
        chunks: list[bytes] = []
        size = 0
        while size <= MAX_BYTES:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)
    finally:
        conn.close()


def _open(url: str, timeout: float) -> bytes:
    """真发请求（测试里换掉），最多等 timeout 秒，从连上、发请求、收响应头到收完响应体一起算。

    socket 的超时只管单次读写，对方一点一点慢慢回（响应头或响应体）时卡不住，所以请求放到工作线程里，
    这边按总时长等；到点了就把连接的 socket 关掉（工作线程里阻塞的读马上出错退出），抛 TimeoutError。"""
    holder: dict = {}
    fut = _executor().submit(_fetch, url, timeout, holder)
    try:
        return fut.result(timeout=timeout)
    except TimeoutError:
        # 两个工作线程都忙、这个请求还在排队：取消掉，不再发一个已经没人要结果的请求（PR #7 Codex 第 2 轮建议）
        if fut.cancel():
            raise TimeoutError("高德请求超时（排队没轮到）") from None
        conn = holder.get("conn")
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        raise TimeoutError("高德请求超时") from None


def _call(base: str, params: dict, deadline: float) -> dict:
    remaining = deadline - _clock()
    if remaining <= 0:
        log.warning("高德请求超时（8 秒内没算完）：%s", base)
        raise AmapError()
    url = f"{base}?{urlencode({**params, 'key': key()})}"
    try:
        raw = _open(url, remaining)
        if len(raw) > MAX_BYTES:
            raise ValueError("响应太大")
        data = json.loads(raw)
    except (OSError, TimeoutError, ValueError, urllib.error.URLError, http.client.HTTPException) as exc:
        # 只记异常类型，不记异常文字（里面可能带 URL）
        log.warning("高德请求失败 %s：%s", redact(url), type(exc).__name__)
        raise AmapError() from None
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        info = data.get("info") if isinstance(data, dict) else None
        code = data.get("infocode") if isinstance(data, dict) else None
        log.warning("高德返回错误 %s：%s %s", redact(url), code, info)
        raise AmapError()
    return data


def geocode(address: str, deadline: float) -> list[dict]:
    """地址 → 候选 [{name, location}]（去掉重复的坐标，最多 8 个）。"""
    data = _call(GEO_URL, {"address": address, "output": "JSON"}, deadline)
    out: list[dict] = []
    seen = set()
    for g in data.get("geocodes") or []:
        if not isinstance(g, dict):
            continue
        loc = g.get("location")
        if not isinstance(loc, str) or not is_location(loc) or loc in seen:
            continue
        seen.add(loc)
        name = g.get("formatted_address")
        out.append({"name": name if isinstance(name, str) and name else address, "location": loc})
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def driving_meters(origin: str, destination: str, deadline: float) -> int:
    data = _call(DRIVING_URL, {"origin": origin, "destination": destination, "extensions": "base"}, deadline)
    try:
        meters = int(data["route"]["paths"][0]["distance"])
    except (KeyError, IndexError, TypeError, ValueError):
        log.warning("高德驾车路径规划没有给出距离")
        raise AmapError() from None
    if meters <= 0:
        raise AmapError()
    return meters
