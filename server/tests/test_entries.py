"""记账接口（plan.md PR7、L6-9、L6-11、D6；design.md 第 8 节第 7、8 条）。"""

import uuid

import pytest

from app import db

from .conftest import assert_cross_user_404
from .ledger_helpers import count, insert_car_trip, local_entry, new_trip, stored_files, trip_entry, uploaded


def _post(c, **body):
    body.setdefault("id", str(uuid.uuid4()))
    return c.post("/api/entries", json=body)


def test_create_trip_entry_returns_strings(user_a):
    c = user_a.client
    trip = new_trip(c)
    r = _post(c, mode="trip", trip_id=trip["id"], date="2026-11-11", amt_lodging="450.5", description=" 售后 ")
    assert r.status_code == 201
    js = r.json()
    assert js["amt_lodging"] == "450.50" and js["amt_transport"] == "0.00" and js["total"] == "450.50"
    assert js["description"] == "售后"
    assert js["trip"]["region"] == "南京江宁" and js["client"] is None
    assert js["invoice_count"] == js["other_count"] == 0


def test_design_8_7_four_amounts_blank_or_zero_skipped_all_empty_pending(user_a):
    """第 8 节第 7 条：一次填 4 个金额，空框或 0 不记；全空 / 全 0 也能存，标「待补」（黄总 12/1 反馈）。"""
    c = user_a.client
    trip = new_trip(c)
    base = {"mode": "trip", "trip_id": trip["id"], "date": "2026-11-11"}
    for amounts in ({}, {"amt_transport": "", "amt_lodging": " "}, {"amt_transport": "0", "amt_office": "0.00"}):
        r = _post(c, **base, **amounts)
        assert r.status_code == 201, amounts
        assert r.json()["pending"] is True and r.json()["total"] == "0.00"
    r = _post(c, **base, amt_transport="12", amt_lodging="", amt_entertain="0", amt_office="3.4")
    assert r.status_code == 201
    js = r.json()
    assert js["pending"] is False
    assert (js["amt_transport"], js["amt_lodging"], js["amt_entertain"], js["amt_office"]) == (
        "12.00",
        "0.00",
        "0.00",
        "3.40",
    )
    assert js["total"] == "15.40"
    assert count(db.entries) == 4  # 3 笔待补 + 这一笔


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("1.005", "交通费最多两位小数"),
        ("0.001", "交通费最多两位小数"),
        ("-5", "交通费不能是负数"),
        ("1,234.5", "交通费要填数字"),
        ("１２", "交通费要填数字"),  # 全角由前端转好；服务端只收 ASCII
        ("1e3", "交通费要填数字"),
        ("NaN", "交通费要填数字"),
        ("123456789", "交通费太大了"),
    ],
)
def test_amount_validation(user_a, raw, message):
    """金额超过两位小数被拒绝（plan.md PR7 验收）；负数、非数字、太大都拒绝，不写库。"""
    c = user_a.client
    trip = new_trip(c)
    r = _post(c, mode="trip", trip_id=trip["id"], date="2026-11-11", amt_transport=raw)
    assert r.status_code == 422
    assert r.json()["message"] == message and r.json()["fields"] == ["amt_transport"]
    assert count(db.entries) == 0


def test_amount_must_be_string(user_a):
    trip = new_trip(user_a.client)
    r = _post(user_a.client, mode="trip", trip_id=trip["id"], date="2026-11-11", amt_transport=12.5)
    assert r.status_code == 422


def test_same_client_id_twice_creates_one_entry(user_a):
    """重复提交同一个客户端 id（断网重试）只有一条，第二次返回已有的那条（plan.md L6-11）。"""
    c = user_a.client
    trip = new_trip(c)
    body = {"id": str(uuid.uuid4()), "mode": "trip", "trip_id": trip["id"], "date": "2026-11-11", "amt_transport": "9"}
    r1 = c.post("/api/entries", json=body)
    r2 = c.post("/api/entries", json={**body, "amt_transport": "99"})
    assert (r1.status_code, r2.status_code) == (201, 200)
    assert r2.json()["id"] == r1.json()["id"] and r2.json()["amt_transport"] == "9.00"
    assert count(db.entries) == 1


def test_client_id_of_other_users_entry_conflicts_without_leaking(user_a, user_b):
    trip = new_trip(user_a.client)
    mine = trip_entry(user_a.client, trip["id"], description="甲的摘要")
    """乙拿甲的记账 id 提交：判重按 (user_id, id)，不能读到、改到甲的那行（409，不 500，不回显甲的任何字段）。"""
    r = _post(user_b.client, id=mine["id"], mode="local", client="乙", date="2026-11-11", amt_office="1")
    assert r.status_code == 409
    assert set(r.json()) == {"error", "message"} and "甲的摘要" not in r.text and trip["id"] not in r.text
    got = user_a.client.get(f"/api/entries/{mine['id']}").json()
    assert (got["description"], got["mode"], got["amt_transport"], got["amt_office"]) == (
        "甲的摘要",
        "trip",
        "100.00",
        "0.00",
    )
    assert count(db.entries) == 1
    listed = user_b.client.get("/api/entries", params={"month": "2026-11"}).json()
    assert listed["trip_groups"] == [] and listed["local_groups"] == []
    # 乙用甲的 id 去 PUT：同样 404，甲的不变
    body = {"mode": "local", "client": "乙", "date": "2026-11-11", "amt_office": "1"}
    assert user_b.client.put(f"/api/entries/{mine['id']}", json=body).status_code == 404


def test_trip_entry_needs_own_trip(user_a, user_b):
    """出差记账必须挂自己的行程：没填拒绝；别人的行程 404；PUT 改成别人的行程 404 且不改动。"""
    a_trip = new_trip(user_a.client)
    b_trip = new_trip(user_b.client)
    c = user_a.client
    r = _post(c, mode="trip", date="2026-11-11", amt_transport="1")
    assert r.status_code == 422 and r.json()["message"] == "请选行程"
    r = _post(c, mode="trip", trip_id=b_trip["id"], date="2026-11-11", amt_transport="1")
    assert r.status_code == 404
    r = _post(c, mode="trip", trip_id="nonsense", date="2026-11-11", amt_transport="1")
    assert r.status_code == 404
    mine = trip_entry(c, a_trip["id"])
    body = {"mode": "trip", "trip_id": b_trip["id"], "date": "2026-11-11", "amt_transport": "1"}
    assert c.put(f"/api/entries/{mine['id']}", json=body).status_code == 404
    assert c.get(f"/api/entries/{mine['id']}").json()["trip_id"] == a_trip["id"]
    assert count(db.entries) == 1


def test_entry_date_outside_trip_allowed(user_a):
    """L6-9：记账日期不限在行程内（提前买票），只由前端提示。"""
    trip = new_trip(user_a.client, start="2026-11-10", end="2026-11-13")
    e = trip_entry(user_a.client, trip["id"], date="2026-10-28")
    assert e["date"] == "2026-10-28"


def test_design_8_8_trip_by_trip_local_by_client_and_date(user_a):
    """第 8 节第 8 条：出差按行程成行，本地按「客户 + 日期」成行；客户名去首尾空格后完全一样才合并。"""
    c = user_a.client
    trip = new_trip(c, start="2026-11-10", end="2026-11-13")
    trip_entry(c, trip["id"], date="2026-11-10", amt_transport="10")
    trip_entry(c, trip["id"], date="2026-11-12", amt_lodging="20")
    local_entry(c, client=" 无锡XX公司 ", date="2026-11-05", amt_entertain="30")
    local_entry(c, client="无锡XX公司", date="2026-11-05", amt_lodging="40")
    local_entry(c, client="无锡XX公司", date="2026-11-19", amt_lodging="50")
    local_entry(c, client="无锡XX", date="2026-11-05", amt_office="60")

    listed = c.get("/api/entries", params={"month": "2026-11"}).json()
    assert len(listed["trip_groups"]) == 1 and len(listed["trip_groups"][0]["entries"]) == 2
    groups = sorted((g["date"], g["client"], g["totals"]["expense"]) for g in listed["local_groups"])
    assert groups == [
        ("2026-11-05", "无锡XX", "60.00"),
        ("2026-11-05", "无锡XX公司", "70.00"),
        ("2026-11-19", "无锡XX公司", "50.00"),
    ]
    assert listed["totals"]["expense"] == "210.00"

    from app.ledger import month_rows

    with db.tx() as conn:
        rows = month_rows(conn, user_a.id, "2026-11")
    assert sorted((r.kind, r.region, r.date_text) for r in rows) == [
        ("local", "无锡XX", "11.5"),
        ("local", "无锡XX公司", "11.19"),
        ("local", "无锡XX公司", "11.5"),
        ("trip", "南京江宁", "11.10-11.13"),
    ]


def test_suggest_and_local_client_trimmed(user_a):
    e = local_entry(user_a.client, client="  无锡XX公司\t")
    assert e["client"] == "无锡XX公司"
    r = _post(user_a.client, mode="local", client="  ", date="2026-11-11", amt_office="1")
    assert r.status_code == 422 and r.json()["fields"] == ["client"]


def test_update_entry_changes_mode_and_amounts(user_a):
    """D6：记账可以改（包括出差改本地）。"""
    c = user_a.client
    trip = new_trip(c)
    e = trip_entry(c, trip["id"], amt_transport="100")
    r = c.put(
        f"/api/entries/{e['id']}",
        json={
            "mode": "local",
            "client": "客户甲",
            "date": "2026-11-20",
            "amt_office": "8.8",
            "trip_id": trip["id"],
            "amount_mode": "manual",
        },
    )
    assert r.status_code == 200
    js = r.json()
    assert (js["mode"], js["trip_id"], js["client"], js["amt_transport"], js["amt_office"]) == (
        "local",
        None,
        "客户甲",
        "0.00",
        "8.80",
    )
    body = {"mode": "local", "client": "客户甲", "date": "2026-11-20", "amount_mode": "manual"}
    r = c.put(f"/api/entries/{e['id']}", json=body)
    assert r.status_code == 200 and r.json()["pending"] is True


def test_delete_entry_removes_attachments_and_files(user_a, files_dir):
    c = user_a.client
    trip = new_trip(c)
    e = trip_entry(c, trip["id"])
    keep = trip_entry(c, trip["id"])
    uploaded(c, e["id"])
    uploaded(c, e["id"], kind="other")
    uploaded(c, keep["id"])
    assert len(stored_files(files_dir)) == 3
    assert c.delete(f"/api/entries/{e['id']}").status_code == 204
    assert c.get(f"/api/entries/{e['id']}").status_code == 404
    assert count(db.attachments) == 1 and len(stored_files(files_dir)) == 1
    assert c.get(f"/api/entries/{keep['id']}").json()["invoice_count"] == 1


def test_car_toll_entry_is_read_only_here(user_a):
    """带 car_trip_id 的过路费记账只能回车补页改：改、删返回 409；能读、能挂附件（L4）。"""
    c = user_a.client
    trip = new_trip(c)
    _, toll_id = insert_car_trip(user_a.id, trip["id"])
    body = {"mode": "trip", "trip_id": trip["id"], "date": "2026-11-11", "amt_transport": "1"}
    r = c.put(f"/api/entries/{toll_id}", json=body)
    assert r.status_code == 409 and r.json()["message"] == "这笔是车补的过路费，请回车补页修改"
    assert c.delete(f"/api/entries/{toll_id}").status_code == 409
    js = c.get(f"/api/entries/{toll_id}").json()
    assert js["car_trip_id"] is not None and js["amt_transport"] == "30.00"
    uploaded(c, str(toll_id))
    assert c.get(f"/api/entries/{toll_id}").json()["invoice_count"] == 1


def test_list_by_month_and_by_trip(user_a):
    c = user_a.client
    trip = new_trip(c, start="2026-10-30", end="2026-11-02")
    trip_entry(c, trip["id"], date="2026-10-30", amt_transport="1")
    trip_entry(c, trip["id"], date="2026-11-02", amt_transport="2")
    local_entry(c, date="2026-12-01")
    nov = c.get("/api/entries", params={"month": "2026-11"}).json()
    assert nov["month"] == "2026-11" and nov["totals"]["expense"] == "2.00" and nov["local_groups"] == []
    assert nov["trip_groups"][0]["trip"]["subsidy_month"] == "2026-11"
    by_trip = c.get("/api/entries", params={"trip_id": trip["id"]}).json()
    assert by_trip["totals"]["expense"] == "3.00"
    # 默认本月（假时钟 2026-11-30）
    assert c.get("/api/entries").json()["month"] == "2026-11"
    assert c.get("/api/entries", params={"month": "2026-13"}).status_code == 422


def test_entry_isolation(user_a, user_b):
    """用户乙读、改、删用户甲的记账一律 404；甲的数据不变；乙的列表里没有甲的。"""
    trip = new_trip(user_a.client)
    e = trip_entry(user_a.client, trip["id"], description="甲的")
    body = {"mode": "local", "client": "乙", "date": "2026-11-11", "amt_office": "1"}
    for method in ("GET", "PUT", "DELETE"):
        assert_cross_user_404(user_b.client, method, f"/api/entries/{e['id']}", json=body if method == "PUT" else None)
    assert user_a.client.get(f"/api/entries/{e['id']}").json()["description"] == "甲的"
    listed = user_b.client.get("/api/entries", params={"month": "2026-11"}).json()
    assert listed["trip_groups"] == [] and listed["local_groups"] == []


def test_entries_require_login(client):
    assert client.get("/api/entries").status_code == 401
    assert client.post("/api/entries", json={}).status_code == 401


def _race_once(user_a) -> list[int]:
    import threading

    from .conftest import login, new_client

    trip = new_trip(user_a.client)
    e = trip_entry(user_a.client, trip["id"])
    clients = [new_client() for _ in range(3)]
    for c in clients:
        assert login(c, user_a.phone).status_code == 200
    body = {"mode": "trip", "trip_id": trip["id"], "date": "2026-11-11", "amt_transport": "5"}
    calls = [
        (clients[0].delete, f"/api/trips/{trip['id']}", {}),
        (clients[1].post, "/api/entries", {"json": {**body, "id": str(uuid.uuid4())}}),
        (clients[2].put, f"/api/entries/{e['id']}", {"json": {**body, "amount_mode": "manual"}}),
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
    # 行程删掉了，就不该留下挂在它上面的记账
    assert user_a.client.get(f"/api/trips/{trip['id']}").status_code == 404
    assert count(db.entries) == 0
    return results


def test_concurrent_trip_delete_and_entry_write_no_500(user_a):
    """删行程和往这个行程记账、改账同时进行：按「行程 → 记账」的顺序加锁。

    结果只会是成功或 404，不会撞外键 500、不会死锁。"""
    for _ in range(5):
        results = _race_once(user_a)
        assert len(results) == 3 and all(code in (200, 201, 404) for code in results), results
