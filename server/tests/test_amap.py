"""高德算公里（plan.md PR13、L6-1）。

不真调高德，用 tests/fixtures/amap/ 里录好的响应（录制：tests/tools/record_amap.py）。
"""

import http.client
import json
import logging
import urllib.error
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from app import amap

FIXTURES = Path(__file__).parent / "fixtures" / "amap"
INDEX = json.loads((FIXTURES / "index.json").read_text("utf-8"))
FAKE_KEY = "fake-amap-key-0123456789abcdef"


class FakeAmap:
    """按录好的响应回答；记下收到的 URL（核对 Key 确实带上了、日志里却没有）。"""

    def __init__(self):
        self.urls: list[str] = []
        self.override: dict[str, object] = {}

    def __call__(self, url: str, timeout: float) -> bytes:
        self.urls.append(url)
        assert 0 < timeout <= amap.TIMEOUT
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        assert q["key"] == FAKE_KEY
        base = f"{parts.scheme}://{parts.netloc}{parts.path}"
        if base in self.override:
            v = self.override[base]
            if isinstance(v, BaseException):
                raise v
            return v if isinstance(v, bytes) else json.dumps(v).encode()
        if base == amap.GEO_URL:
            name = INDEX["geo"].get(q["address"])
            if name is None:
                empty = {"status": "1", "info": "OK", "infocode": "10000", "count": "0", "geocodes": []}
                return json.dumps(empty).encode()
        elif base == amap.DRIVING_URL:
            name = INDEX["driving"][f"{q['origin']}|{q['destination']}"]
        else:
            raise AssertionError(f"没想到的地址 {base}")
        return (FIXTURES / name).read_bytes()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("AMAP_KEY", FAKE_KEY)
    f = FakeAmap()
    monkeypatch.setattr(amap, "_open", f)
    return f


def _distance(c, origin="无锡", destination="上海", **kw):
    return c.post("/api/amap/distance", json={"origin": origin, "destination": destination, **kw})


# ---------------------------------------------------------------------------
# 舍入（L6-1）


def test_rounding_multiply_then_round():
    assert amap.billed_km(Decimal("139.6"), True) == 279  # 139.6 × 2 = 279.2 → 279（不是 140 × 2 = 280）
    assert amap.billed_km(Decimal("139.6"), False) == 140
    assert amap.billed_km(Decimal("139.25"), True) == 279  # 278.5 → 279（四舍五入，不是银行家舍入）
    assert amap.billed_km(Decimal("0.5"), False) == 1
    assert amap.oneway_km(139550) == Decimal("139.6")
    assert amap.oneway_km(131352) == Decimal("131.4")
    assert amap.oneway_km(49) == Decimal("0.0")


def test_redact():
    url = f"https://restapi.amap.com/v3/geocode/geo?address=x&key={FAKE_KEY}&output=JSON"
    assert FAKE_KEY not in amap.redact(url) and "key=***" in amap.redact(url)
    assert amap.redact(f"https://x/?key={FAKE_KEY}") == "https://x/?key=***"


# ---------------------------------------------------------------------------
# 开关


def test_config_says_off_without_key(user_a, monkeypatch):
    monkeypatch.delenv("AMAP_KEY", raising=False)
    assert user_a.client.get("/api/config").json() == {"amap": False}
    r = _distance(user_a.client)
    assert r.status_code == 404 and r.json()["error"] == "amap_off"
    monkeypatch.setenv("AMAP_KEY", "  ")
    assert user_a.client.get("/api/config").json() == {"amap": False}


def test_config_on_with_key_never_exposes_key(user_a, fake):
    r = user_a.client.get("/api/config")
    assert r.json() == {"amap": True} and FAKE_KEY not in r.text


def test_requires_login(client, fake):
    assert client.get("/api/config").status_code == 401
    assert _distance(client).status_code == 401
    assert fake.urls == []


# ---------------------------------------------------------------------------
# 录好的真实响应


def test_wuxi_to_pudong_round_trip_in_range(user_a, fake):
    """plan.md PR13 验收：无锡到上海往返在 270–290 公里之间（无锡市 → 上海市浦东新区，单程 138.1）。"""
    r = _distance(user_a.client, "无锡市", "上海市浦东新区")
    assert r.status_code == 200, r.text
    js = r.json()
    assert js["status"] == "ok" and js["meters"] == 138143
    assert js["oneway_km"] == "138.1"
    assert 270 <= int(js["km_round_trip"]) <= 290 and js["km_round_trip"] == "276"
    assert js["km_one_way"] == "138"
    assert js["origin"]["name"] == "江苏省无锡市"
    assert FAKE_KEY not in r.text


def test_city_centers_wuxi_shanghai(user_a, fake):
    """只写「无锡」「上海」时高德取两个市中心（市政府 → 人民广场），单程 131.4，往返 263。"""
    js = _distance(user_a.client, "无锡", "上海").json()
    assert (js["oneway_km"], js["km_round_trip"], js["km_one_way"]) == ("131.4", "263", "131")
    # 一共 3 次请求：两次地理编码、一次驾车
    assert [urlsplit(u).path for u in fake.urls] == [
        "/v3/geocode/geo",
        "/v3/geocode/geo",
        "/v3/direction/driving",
    ]


def test_ambiguous_place_returns_candidates_then_uses_pick(user_a, fake):
    c = user_a.client
    js = _distance(c, "中山路", "上海").json()
    assert js["status"] == "choose" and js["destination"] is None
    cands = js["origin"]["candidates"]
    assert js["origin"]["query"] == "中山路" and 2 <= len(cands) <= amap.MAX_CANDIDATES
    assert all(amap.is_location(x["location"]) and x["name"] for x in cands)
    assert not any(urlsplit(u).path.endswith("driving") for u in fake.urls)  # 没定下来不算距离
    # 点选一个候选后再算：这一头不再查地理编码。用无锡的坐标，正好有录好的驾车响应
    fake.urls.clear()
    wuxi = "120.311889,31.491064"
    js = _distance(c, "中山路", "上海", origin_location=wuxi).json()
    assert js["status"] == "ok" and js["origin"] == {"name": "中山路", "location": wuxi}
    assert [urlsplit(u).path for u in fake.urls] == ["/v3/geocode/geo", "/v3/direction/driving"]


def test_not_found(user_a, fake):
    r = _distance(user_a.client, "不存在的地方xyz", "上海")
    assert r.status_code == 422 and r.json()["error"] == "amap_not_found" and r.json()["fields"] == ["origin"]


def test_bad_location_rejected(user_a, fake):
    r = _distance(user_a.client, origin_location="1,2&key=x")
    assert r.status_code == 422
    assert fake.urls == []


def test_blank_places(user_a, fake):
    assert _distance(user_a.client, " ", "上海").status_code == 422
    assert _distance(user_a.client, "无锡", "").status_code == 422


# ---------------------------------------------------------------------------
# 失败：超时、网络、高德报错、看不懂 → 「没算出来，请手填」，日志里没有 Key


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("timed out"),
        OSError("network is unreachable"),
        urllib.error.URLError(f"<urlopen error ?key={FAKE_KEY}>"),
        ConnectionResetError(),
        http.client.IncompleteRead(b"{"),
        b"not json",
        {"status": "0", "info": "INVALID_USER_KEY", "infocode": "10001"},
        {"status": "0", "info": "DAILY_QUERY_OVER_LIMIT", "infocode": "10003"},
        {"status": "1", "route": {"paths": []}},
        {"status": "1", "route": {"paths": [{"distance": "abc"}]}},
    ],
)
def test_failures_say_fill_by_hand_and_never_log_key(user_a, fake, caplog, failure):
    target = amap.DRIVING_URL if isinstance(failure, dict) and failure.get("route") else amap.GEO_URL
    fake.override[target] = failure
    with caplog.at_level(logging.DEBUG):
        r = _distance(user_a.client)
    assert r.status_code == 502
    assert r.json() == {"error": "amap_failed", "message": "没算出来，请手填"}
    assert fake.urls  # Key 确实发给了高德
    assert FAKE_KEY not in caplog.text and FAKE_KEY not in r.text
    assert "高德" in caplog.text


def test_success_logs_have_no_key(user_a, fake, caplog):
    with caplog.at_level(logging.DEBUG):
        assert _distance(user_a.client).status_code == 200
    assert FAKE_KEY not in caplog.text


def test_whole_flow_capped_at_8_seconds(user_a, fake, monkeypatch):
    """超时 8 秒是整个流程的：前面的请求用掉了时间，后面的请求只给剩下的；用完了直接失败、不再发请求。"""
    now = [1000.0]
    monkeypatch.setattr(amap, "_clock", lambda: now[0])
    timeouts = []
    real = fake.__call__

    def slow(url, timeout):
        timeouts.append(timeout)
        now[0] += 5  # 每次请求花 5 秒
        return real(url, timeout)

    monkeypatch.setattr(amap, "_open", slow)
    r = _distance(user_a.client)
    assert r.status_code == 502 and r.json()["message"] == "没算出来，请手填"
    assert timeouts == [8.0, 3.0]  # 第三次（驾车）时已经超过 8 秒，没有发出去


def test_amap_and_car_trip_save_together(user_a, fake):
    """高德算出的值带回车补：没改是 amap，改过是 amap_edited。"""
    c = user_a.client
    js = _distance(c, "无锡市", "上海市浦东新区").json()
    from .ledger_helpers import new_car_trip

    saved = new_car_trip(c, km=js["km_round_trip"], amap_oneway_km=js["oneway_km"])
    assert (saved["km"], saved["km_source"], saved["amap_oneway_km"]) == ("276", "amap", "138.1")
    edited = new_car_trip(c, km="280", amap_oneway_km=js["oneway_km"])
    assert edited["km_source"] == "amap_edited"


def test_fixtures_contain_no_key_material():
    """录好的响应里没有 key 参数（录制时抹掉；高德的响应本来也不带）。"""
    for p in FIXTURES.iterdir():
        text = p.read_text("utf-8")
        assert "key=" not in text and '"key"' not in text, p.name


def test_slow_drip_response_cut_at_deadline(monkeypatch):
    """对方一点一点慢慢回数据：每次读都没超时，但总时间到了就停（urlopen 的超时只管单次读写）。"""
    now = [0.0]
    monkeypatch.setattr(amap, "_clock", lambda: now[0])

    class Slow:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            now[0] += 3  # 每块 3 秒
            return b"x"

    monkeypatch.setattr(amap.urllib.request, "urlopen", lambda req, timeout: Slow())
    with pytest.raises(TimeoutError):
        amap._open("https://restapi.amap.com/v3/geocode/geo?key=x", 8)
    assert now[0] <= 12
