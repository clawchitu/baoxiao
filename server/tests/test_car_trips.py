"""车补记录和过路费联动（plan.md PR9 验收、L4、L5、L6-1、L6-2、L6-6、L6-7、L6-13、L6-14；design.md 5.1）。"""

import uuid

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.routes import car_trips as car_routes

from .conftest import CSRF, ORIGIN, assert_cross_user_404
from .ledger_helpers import (
    PNG,
    car_body,
    count,
    new_car_trip,
    new_trip,
    stored_files,
    trip_entry,
    upload_nav,
    uploaded,
)


def _entries(car_id: str) -> list:
    with db.tx() as conn:
        return conn.execute(
            sa.select(db.entries).where(db.entries.c.car_trip_id == uuid.UUID(car_id)).order_by(db.entries.c.id)
        ).all()


def _car_row(car_id: str):
    with db.tx() as conn:
        return conn.execute(sa.select(db.car_trips).where(db.car_trips.c.id == uuid.UUID(car_id))).first()


def _put(c, car: dict, **kw):
    body = car_body(**kw)
    return c.put(f"/api/car-trips/{car['id']}", json=body)


# ---------------------------------------------------------------------------
# 基本字段


def test_create_defaults_round_trip_amount_and_month(user_a):
    c = user_a.client
    js = new_car_trip(c)
    assert js["round_trip"] is True  # 默认往返
    assert js["km"] == "279" and js["rate"] == "1.5" and js["amount"] == "418.50"
    assert js["month"] == "2026-11" and js["km_source"] == "manual" and js["amap_oneway_km"] is None
    assert js["toll"] is None and js["trip"] is None and js["nav_count"] == 0
    assert count(db.entries) == 0


def test_month_is_end_date_month(user_a):
    """车补按结束日所在月归属（design.md 5.1）。"""
    c = user_a.client
    js = new_car_trip(c, start_date="2026-10-31", end_date="2026-11-01")
    assert js["month"] == "2026-11"
    assert [x["id"] for x in c.get("/api/car-trips?month=2026-11").json()["items"]] == [js["id"]]
    assert c.get("/api/car-trips?month=2026-10").json()["items"] == []


def test_single_day_and_date_order(user_a):
    c = user_a.client
    js = new_car_trip(c, start_date="2026-11-24", end_date=None)
    assert js["start_date"] == js["end_date"] == "2026-11-24"
    r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), start_date="2026-11-25", end_date="2026-11-24"))
    assert r.status_code == 422 and r.json()["fields"] == ["end_date"]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("279.25", "公里数最多一位小数"),
        ("0", "公里数要大于 0"),
        ("0.0", "公里数要大于 0"),
        ("-5", "公里数要大于 0"),
        ("abc", "公里数要填数字"),
        ("１２", "公里数要填数字"),
        ("", "请填公里数"),
        ("123456", "公里数太大了"),
    ],
)
def test_km_validation(user_a, raw, message):
    r = user_a.client.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), km=raw))
    assert r.status_code == 422
    assert r.json()["message"] == message and r.json()["fields"] == ["km"]
    assert count(db.car_trips) == 0


def test_km_one_decimal_kept(user_a):
    js = new_car_trip(user_a.client, km="139.5", round_trip=False)
    assert js["km"] == "139.5" and js["amount"] == "209.25" and js["round_trip"] is False


def test_work_content_at_most_20_chars(user_a):
    """L6-2：工作内容限 20 字（车补单那一列窄）。"""
    c = user_a.client
    assert new_car_trip(c, work_content="字" * 20)["work_content"] == "字" * 20
    r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), work_content="字" * 21))
    assert r.status_code == 422 and r.json()["message"] == "工作内容最多 20 个字"
    r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), work_content="  "))
    assert r.status_code == 422 and r.json()["fields"] == ["work_content"]


def test_places_required(user_a):
    c = user_a.client
    for f in ("origin", "destination"):
        r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), **{f: " "}))
        assert r.status_code == 422 and r.json()["fields"] == [f]


def test_km_source_from_amap_oneway(user_a):
    """L6-1：带了高德单程且公里数等于按它算出的值 → amap；改过 → amap_edited；没带 → manual（手填不翻倍）。"""
    c = user_a.client
    js = new_car_trip(c, km="279", amap_oneway_km="139.6")
    assert (js["km_source"], js["amap_oneway_km"], js["km"]) == ("amap", "139.6", "279")
    # 改车补页切单程 / 往返用的两种填法，按服务端的舍入规则给
    assert js["amap_km"] == {"round_trip": "279", "one_way": "140"}
    assert new_car_trip(c, km="279")["amap_km"] is None
    js = new_car_trip(c, km="140", amap_oneway_km="139.6", round_trip=False)
    assert js["km_source"] == "amap"
    js = new_car_trip(c, km="280", amap_oneway_km="139.6")
    assert js["km_source"] == "amap_edited"
    js = new_car_trip(c, km="139.6", round_trip=True)
    assert (js["km_source"], js["km"]) == ("manual", "139.6")
    # 改车补：去掉高德单程就是手填
    r = _put(c, js, km="200", amap_oneway_km=None)
    assert r.json()["km_source"] == "manual"


def test_idempotent_create_and_foreign_id_conflict(user_a, user_b):
    c = user_a.client
    body = car_body(id=str(uuid.uuid4()), toll_amount="35")
    r1 = c.post("/api/car-trips", json=body)
    r2 = c.post("/api/car-trips", json=body)
    assert (r1.status_code, r2.status_code) == (201, 200)
    assert r1.json()["id"] == r2.json()["id"]
    assert count(db.car_trips) == 1 and count(db.entries) == 1
    # 乙拿甲的 id 提交：409，不读不改甲的
    r = user_b.client.post("/api/car-trips", json={**body, "km": "1"})
    assert r.status_code == 409 and "km" not in r.json()
    assert c.get(f"/api/car-trips/{body['id']}").json()["km"] == "279"


# ---------------------------------------------------------------------------
# 过路费联动（L4、L5、L6-7）


def test_toll_with_trip_becomes_trip_entry_on_end_date(user_a):
    c = user_a.client
    trip = new_trip(c, start="2026-11-24", end="2026-11-26")
    js = new_car_trip(c, trip_id=trip["id"], toll_amount="35.5")
    assert js["trip"]["id"] == trip["id"]
    toll = js["toll"]
    assert toll["amount"] == "35.50" and toll["mode"] == "trip" and toll["date"] == "2026-11-25"
    [e] = _entries(js["id"])
    assert e.mode == "trip" and str(e.trip_id) == trip["id"] and e.client is None
    assert str(e.date) == "2026-11-25"  # 车补结束日（L6-7）
    assert e.amt_transport == 35.5 and e.amt_lodging == e.amt_entertain == e.amt_office == 0
    assert e.description == "过路费（车补）"
    # 行程的记账列表里能看到，带 car_trip_id（前端显示「来自车补」）
    listed = c.get(f"/api/entries?trip_id={trip['id']}").json()["trip_groups"][0]["entries"]
    assert [x["car_trip_id"] for x in listed] == [js["id"]]


def test_toll_without_trip_is_local_client_defaults_to_destination(user_a):
    c = user_a.client
    js = new_car_trip(c, toll_amount="20")
    assert js["toll"]["mode"] == "local" and js["toll"]["client"] == "上海"
    js2 = new_car_trip(c, toll_amount="20", toll_client=" 上海某公司 ")
    assert js2["toll"]["client"] == "上海某公司"
    groups = c.get("/api/entries?month=2026-11").json()["local_groups"]
    assert sorted(g["client"] for g in groups) == ["上海", "上海某公司"]


def test_toll_validation(user_a):
    c = user_a.client
    for raw, msg in (("1.005", "过路费最多两位小数"), ("-3", "过路费不能是负数"), ("abc", "过路费要填数字")):
        r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), toll_amount=raw))
        assert r.status_code == 422 and r.json()["message"] == msg and r.json()["fields"] == ["toll_amount"]
    assert count(db.car_trips) == 0 and count(db.entries) == 0
    # 0 和空串 = 没有过路费
    assert new_car_trip(c, toll_amount="0")["toll"] is None
    assert new_car_trip(c, toll_amount="0.00")["toll"] is None
    assert count(db.entries) == 0


def test_change_toll_updates_same_entry(user_a):
    c = user_a.client
    js = new_car_trip(c, toll_amount="35")
    [before] = _entries(js["id"])
    r = _put(c, js, toll_amount="42.5", start_date="2026-11-27", end_date="2026-11-28")
    assert r.status_code == 200
    assert r.json()["toll"]["amount"] == "42.50"
    [after] = _entries(js["id"])
    assert after.id == before.id
    assert after.amt_transport == 42.5 and str(after.date) == "2026-11-28"


def test_add_toll_later_and_clear_it(user_a, files_dir):
    """填、改、清空过路费，对应记账跟着新增、修改、删除（PR9 验收）；清空时连同它的附件。"""
    c = user_a.client
    js = new_car_trip(c)
    assert _entries(js["id"]) == []
    js = _put(c, js, toll_amount="30").json()
    [e] = _entries(js["id"])
    uploaded(c, str(e.id))  # 过路费发票
    assert len(stored_files(files_dir)) == 1
    r = _put(c, js, toll_amount="")
    assert r.status_code == 200 and r.json()["toll"] is None
    assert _entries(js["id"]) == []
    assert count(db.attachments) == 0 and stored_files(files_dir) == []
    # 再填上：新的一笔
    js = _put(c, js, toll_amount="12").json()
    assert js["toll"]["amount"] == "12.00" and len(_entries(js["id"])) == 1


def test_attach_and_detach_trip_moves_toll_entry(user_a):
    c = user_a.client
    trip = new_trip(c, start="2026-11-24", end="2026-11-25")
    js = new_car_trip(c, toll_amount="30")
    js = _put(c, js, trip_id=trip["id"], toll_amount="30").json()
    [e] = _entries(js["id"])
    assert e.mode == "trip" and str(e.trip_id) == trip["id"] and e.client is None
    js = _put(c, js, trip_id=None, toll_amount="30", toll_client="客户乙").json()
    [e] = _entries(js["id"])
    assert e.mode == "local" and e.trip_id is None and e.client == "客户乙"
    # 没填客户：默认终点
    js = _put(c, js, toll_amount="30", destination="苏州").json()
    assert _entries(js["id"])[0].client == "苏州"


def test_put_without_toll_field_is_rejected_not_cleared(user_a):
    """PUT 漏了 toll_amount：422，不能当成「清空过路费」把那笔记账和发票删掉。"""
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    uploaded(c, js["toll"]["entry_id"])
    body = car_body()
    del body["toll_amount"]
    r = c.put(f"/api/car-trips/{js['id']}", json=body)
    assert r.status_code == 422 and r.json()["fields"] == ["toll_amount"]
    assert len(_entries(js["id"])) == 1 and count(db.attachments) == 1


def test_toll_entry_read_only_from_entries_api(user_a):
    """这笔记账金额、日期只能从车补页改：记账接口改、删返回 409（PR-B），车补页能改。"""
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    eid = js["toll"]["entry_id"]
    body = {"mode": "local", "client": "上海", "date": "2026-11-25", "amt_transport": "1"}
    r = c.put(f"/api/entries/{eid}", json=body)
    assert r.status_code == 409
    assert c.delete(f"/api/entries/{eid}").status_code == 409
    assert _entries(js["id"])[0].amt_transport == 30


def test_toll_invoice_counts_in_summary(user_a):
    """L4：过路费记账上能加发票，计入首页的单据张数。"""
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    eid = js["toll"]["entry_id"]
    before = c.get("/api/summary?month=2026-11").json()
    assert before["invoice_count"] == 0 and before["expense"] == "30.00"
    uploaded(c, eid, kind="invoice")
    uploaded(c, eid, kind="other")
    after = c.get("/api/summary?month=2026-11").json()
    assert after["invoice_count"] == 1
    got = c.get(f"/api/car-trips/{js['id']}").json()["toll"]
    assert (got["invoice_count"], got["other_count"]) == (1, 1)
    # 车补本身不进主报销单合计
    assert after["total"] == "30.00"


def test_delete_car_trip_deletes_toll_entry_and_files(user_a, files_dir):
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    uploaded(c, js["toll"]["entry_id"])
    assert upload_nav(c, js["id"]).status_code == 201
    other = trip_entry(c, new_trip(c)["id"])  # 别的记账不受影响
    assert len(stored_files(files_dir)) == 2
    r = c.delete(f"/api/car-trips/{js['id']}")
    assert r.status_code == 200 and r.json()["deleted"] == {"toll_entries": 1, "attachments": 2}
    assert count(db.car_trips) == 0 and count(db.attachments) == 0
    assert [str(x) for x in _ids(db.entries)] == [other["id"]]
    assert stored_files(files_dir) == []
    assert c.get(f"/api/car-trips/{js['id']}").status_code == 404


def _ids(table) -> list:
    with db.tx() as conn:
        return list(conn.execute(sa.select(table.c.id)).scalars())


def test_delete_trip_cascades_car_trips_with_preview(user_a, files_dir):
    """L6-6：删除行程连带删车补（和它的过路费记账、导航截图），删除预览里车补数对。"""
    c = user_a.client
    trip = new_trip(c, start="2026-11-24", end="2026-11-25")
    trip_entry(c, trip["id"], date="2026-11-24")
    js = new_car_trip(c, trip_id=trip["id"], toll_amount="30")
    uploaded(c, js["toll"]["entry_id"])
    upload_nav(c, js["id"])
    loose = new_car_trip(c)  # 没挂行程的车补不受影响
    preview = c.get(f"/api/trips/{trip['id']}/delete-preview").json()
    assert preview == {"entries": 2, "attachments": 2, "car_trips": 1}
    r = c.delete(f"/api/trips/{trip['id']}")
    assert r.json()["deleted"] == preview
    assert [str(x) for x in _ids(db.car_trips)] == [loose["id"]]
    assert count(db.entries) == 0 and count(db.attachments) == 0 and stored_files(files_dir) == []


# ---------------------------------------------------------------------------
# 同一个事务：中途失败整体回滚


def _raw_client(c: TestClient) -> TestClient:
    raw = TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False)
    raw.cookies = c.cookies
    return raw


@pytest.fixture
def fail_after_sync(monkeypatch):
    """过路费记账写完之后、提交之前抛错（模拟事务后半段失败）。"""
    real = car_routes.sync_toll

    def boom(*args, **kw):
        real(*args, **kw)
        raise RuntimeError("中途失败")

    monkeypatch.setattr(car_routes, "sync_toll", boom)


def test_create_rolls_back_car_trip_when_toll_fails(user_a, fail_after_sync):
    raw = _raw_client(user_a.client)
    r = raw.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), toll_amount="30"))
    assert r.status_code == 500
    assert count(db.car_trips) == 0 and count(db.entries) == 0


@pytest.mark.parametrize("new_toll", ["45", ""])
def test_update_rolls_back_both_when_toll_fails(user_a, monkeypatch, new_toll):
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    real = car_routes.sync_toll

    def boom(*args, **kw):
        real(*args, **kw)
        raise RuntimeError("中途失败")

    monkeypatch.setattr(car_routes, "sync_toll", boom)
    r = _put(_raw_client(c), js, km="300", toll_amount=new_toll)
    assert r.status_code == 500
    assert _car_row(js["id"]).km == 279
    [e] = _entries(js["id"])
    assert e.amt_transport == 30


def test_toll_entry_failure_rolls_back_car_trip_update(user_a, monkeypatch):
    """记账那一步本身在数据库里失败（违反约束）：车补的改动也不留。"""
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    real = car_routes.sync_toll

    def broken(conn, user_id, car_id, toll):
        return real(conn, user_id, car_id, {**toll, "amt_transport": -1} if toll else toll)

    monkeypatch.setattr(car_routes, "sync_toll", broken)
    r = _put(_raw_client(c), js, km="300", toll_amount="45")
    assert r.status_code == 500
    assert _car_row(js["id"]).km == 279 and _entries(js["id"])[0].amt_transport == 30


# ---------------------------------------------------------------------------
# 导航截图


def test_nav_screenshot_upload(user_a, files_dir):
    c = user_a.client
    js = new_car_trip(c, toll_amount="30")
    r = upload_nav(c, js["id"])
    assert r.status_code == 201
    att = r.json()
    assert att["kind"] == "nav" and att["car_trip_id"] == js["id"] and att["entry_id"] is None
    detail = c.get(f"/api/car-trips/{js['id']}").json()
    assert [x["id"] for x in detail["attachments"]] == [att["id"]] and detail["nav_count"] == 1
    # 导航截图不算单据张数
    assert c.get("/api/summary?month=2026-11").json()["invoice_count"] == 0
    assert c.get(f"/api/attachments/{att['id']}/file").content == PNG
    # 同一个附件 id 重传不多一张
    assert upload_nav(c, js["id"], att_id=att["id"]).status_code == 200
    assert count(db.attachments) == 1
    # 不能用导航截图的 id 往别的车补上传
    other = new_car_trip(c)
    assert upload_nav(c, other["id"], att_id=att["id"]).status_code == 409
    # 删除截图
    assert c.delete(f"/api/attachments/{att['id']}").status_code == 204
    assert stored_files(files_dir) == []


def test_nav_upload_rejects_forged_type(user_a):
    js = new_car_trip(user_a.client)
    r = upload_nav(user_a.client, js["id"], data=b"not an image at all")
    assert r.status_code == 415 and count(db.attachments) == 0


# ---------------------------------------------------------------------------
# 列表、合计、车补标准


def test_list_totals_round_on_total(user_a, admin):
    """L6-14：金额 = 公里总计 × 标准，对总数四舍五入到分（不是逐条舍入再相加）。"""
    assert admin.client.put("/api/settings/car-rate", json={"rate": "1.55"}).status_code == 200
    c = user_a.client
    a1 = new_car_trip(c, km="100.1")
    a2 = new_car_trip(c, km="100.1")
    assert a1["amount"] == a2["amount"] == "155.16"  # 155.155 → 155.16
    js = c.get("/api/car-trips?month=2026-11").json()
    assert js["km_total"] == "200.2" and js["rate"] == "1.55"
    assert js["amount"] == "310.31"  # 200.2 × 1.55 = 310.31，不是 155.16 × 2 = 310.32
    s = c.get("/api/summary?month=2026-11").json()
    assert (s["car_km"], s["car_amount"], s["car_rate"]) == ("200.2", "310.31", "1.55")
    # 首页大数 = 报销单 + 车补单，车补用月总额（310.31），不是逐条加（310.32）
    assert (s["total"], s["grand_total"]) == ("0.00", "310.31")
    assert [x["id"] for x in s["recent_cars"]] == [a2["id"], a1["id"]]


def test_list_order_and_trip_brief(user_a):
    c = user_a.client
    trip = new_trip(c, start="2026-11-20", end="2026-11-22")
    late = new_car_trip(c, start_date="2026-11-21", end_date="2026-11-21", trip_id=trip["id"])
    early = new_car_trip(c, start_date="2026-11-02", end_date="2026-11-02")
    items = c.get("/api/car-trips?month=2026-11").json()["items"]
    assert [x["id"] for x in items] == [early["id"], late["id"]]
    assert items[1]["trip"]["region"] == "南京江宁"


def test_rate_change_used_by_new_reads(user_a, admin):
    """L6-13：标准改了之后，预览和接口读到的都是当前值。"""
    c = user_a.client
    js = new_car_trip(c)
    assert js["amount"] == "418.50"
    assert admin.client.put("/api/settings/car-rate", json={"rate": "2"}).json()["rate"] == "2"
    assert c.get(f"/api/car-trips/{js['id']}").json()["amount"] == "558.00"
    assert c.get("/api/rules/car-amount?km=279").json() == {"km": "279", "rate": "2", "amount": "558.00"}


def test_car_amount_preview(user_a):
    c = user_a.client
    assert c.get("/api/rules/car-amount?km=279").json() == {"km": "279", "rate": "1.5", "amount": "418.50"}
    assert c.get("/api/rules/car-amount").json() == {"km": None, "rate": "1.5", "amount": None}
    r = c.get("/api/rules/car-amount?km=1.25")
    assert r.status_code == 422 and r.json()["message"] == "公里数最多一位小数"


def test_list_bad_month(user_a):
    assert user_a.client.get("/api/car-trips?month=2026-13").status_code == 422
    assert user_a.client.get("/api/car-trips?month=%00").status_code == 422


# ---------------------------------------------------------------------------
# 隔离


def test_car_trip_isolation(user_a, user_b, files_dir):
    a, b = user_a.client, user_b.client
    js = new_car_trip(a, toll_amount="30")
    nav = upload_nav(a, js["id"]).json()
    url = f"/api/car-trips/{js['id']}"
    for method in ("GET", "PUT", "DELETE"):
        assert_cross_user_404(b, method, url, json=car_body() if method == "PUT" else None)
    r = upload_nav(b, js["id"])
    assert r.status_code == 404
    for method in ("GET", "PATCH", "DELETE"):
        path = f"/api/attachments/{nav['id']}" + ("/file" if method == "GET" else "")
        assert_cross_user_404(b, method, path, json={"kind": "invoice"} if method == "PATCH" else None)
    # 乙的列表、首页看不到甲的车补
    assert b.get("/api/car-trips?month=2026-11").json()["items"] == []
    assert b.get("/api/summary?month=2026-11").json()["car_km"] == "0"
    # 甲的照旧
    assert a.get(url).json()["toll"]["amount"] == "30.00" and len(stored_files(files_dir)) == 1


def test_cannot_attach_car_trip_to_other_users_trip(user_a, user_b):
    trip_b = new_trip(user_b.client)
    c = user_a.client
    r = c.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()), trip_id=trip_b["id"], toll_amount="30"))
    assert r.status_code == 404
    assert count(db.car_trips) == 0 and count(db.entries) == 0
    js = new_car_trip(c)
    assert _put(c, js, trip_id=trip_b["id"]).status_code == 404
    assert _car_row(js["id"]).trip_id is None
    # 不合法的 id 也是 404
    assert _put(c, js, trip_id="not-a-uuid").status_code == 404
    assert c.get("/api/car-trips/not-a-uuid").status_code == 404


def test_car_trips_require_login_and_csrf(client, user_a):
    assert client.get("/api/car-trips").status_code == 401
    assert client.post("/api/car-trips", json=car_body(id=str(uuid.uuid4()))).status_code in (401, 403)
    no_csrf = TestClient(app, base_url=ORIGIN)
    no_csrf.cookies = user_a.client.cookies
    r = no_csrf.post("/api/car-trips", json=car_body(id=str(uuid.uuid4())))
    assert r.status_code == 403 and count(db.car_trips) == 0


# ---------------------------------------------------------------------------
# 并发：加锁顺序 行程 → 车补 → 记账 → 附件（app/db.py）


def _race_once(user_a, files_dir) -> list[int]:
    import threading

    from .conftest import login, new_client
    from .ledger_helpers import JPEG

    trip = new_trip(user_a.client, start="2026-11-24", end="2026-11-25")
    car = new_car_trip(user_a.client, trip_id=trip["id"], toll_amount="30")
    clients = [new_client() for _ in range(5)]
    for c in clients:
        assert login(c, user_a.phone).status_code == 200
    toll_id = car["toll"]["entry_id"]
    calls = [
        (clients[0].delete, f"/api/trips/{trip['id']}", {}),
        (
            clients[1].post,
            "/api/car-trips",
            {"json": car_body(id=str(uuid.uuid4()), trip_id=trip["id"], toll_amount="9")},
        ),
        (clients[2].put, f"/api/car-trips/{car['id']}", {"json": car_body(trip_id=trip["id"], toll_amount="50")}),
        (
            clients[3].post,
            f"/api/entries/{toll_id}/attachments",
            {"params": {"id": str(uuid.uuid4()), "kind": "invoice"}, "content": JPEG},
        ),
        (
            clients[4].post,
            f"/api/car-trips/{car['id']}/attachments",
            {"params": {"id": str(uuid.uuid4())}, "content": PNG},
        ),
    ]
    results: list[int] = []
    barrier = threading.Barrier(len(calls))

    def run(fn, url, kw):
        barrier.wait()
        results.append(fn(url, **kw).status_code)

    threads = [threading.Thread(target=run, args=c) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    # 行程删掉了：挂在它上面的车补、过路费记账、附件和文件都不该留下
    assert user_a.client.get(f"/api/trips/{trip['id']}").status_code == 404
    assert count(db.car_trips) == 0 and count(db.entries) == 0 and count(db.attachments) == 0
    assert stored_files(files_dir) == []
    return results


def test_concurrent_trip_delete_and_car_trip_writes_no_500(user_a, files_dir):
    """删行程，同时往这个行程记车补、改它下面的车补和过路费、往过路费记账和车补上传：只会成功或 404，不 500、不死锁。"""
    for _ in range(5):
        results = _race_once(user_a, files_dir)
        assert len(results) == 5 and all(code in (200, 201, 404) for code in results), results
