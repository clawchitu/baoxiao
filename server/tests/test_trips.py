"""行程接口（plan.md PR7、L6-6、D7；design.md 第 8 节第 1、2、19 条）。"""

import uuid

from .conftest import assert_cross_user_404
from .ledger_helpers import (
    JPEG,
    count,
    insert_car_trip,
    insert_nav,
    new_trip,
    stored_files,
    trip_entry,
    uploaded,
)


def test_design_8_1_trip_needs_region_and_start_end_defaults_and_order(user_a):
    """第 8 节第 1 条：行程 = 地点 + 出发日 + 返回日；返回日留空等于出发日；返回日早于出发日拒绝。"""
    c = user_a.client
    trip = new_trip(c, region="  贵阳保利香槟花园 ", start="2026-11-10", end=None)
    assert trip["region"] == "贵阳保利香槟花园"
    assert trip["start_date"] == trip["end_date"] == "2026-11-10"

    r = c.post(
        "/api/trips",
        json={"id": str(uuid.uuid4()), "region": "南京", "start_date": "2026-11-10", "end_date": "2026-11-09"},
    )
    assert r.status_code == 422
    assert r.json()["message"] == "返回日期不能早于出发日期" and r.json()["fields"] == ["end_date"]

    r = c.post("/api/trips", json={"id": str(uuid.uuid4()), "region": "   ", "start_date": "2026-11-10"})
    assert r.status_code == 422 and r.json()["fields"] == ["region"]
    assert c.post("/api/trips", json={"id": str(uuid.uuid4()), "region": "南京"}).status_code == 422  # 出发日必填
    assert (
        c.post("/api/trips", json={"id": str(uuid.uuid4()), "region": "x" * 51, "start_date": "2026-11-10"}).status_code
        == 422
    )
    assert (
        c.post("/api/trips", json={"id": str(uuid.uuid4()), "region": "南京", "start_date": "1999-12-31"}).status_code
        == 422
    )


def test_design_8_2_nights_and_subsidy_by_dates_only(user_a):
    """第 8 节第 2 条：过夜 = 返回日 − 出发日，最少 0；当天往返没有补贴；补贴只按日期算，没有开关。"""
    c = user_a.client
    same_day = new_trip(c, start="2026-11-05", end="2026-11-05")
    assert (same_day["nights"], same_day["subsidy"]) == (0, "0.00")
    three = new_trip(c, start="2026-11-10", end="2026-11-13")
    assert (three["nights"], three["subsidy"], three["subsidy_month"]) == (3, "240.00", "2026-11")
    assert three["cross_month"] is False
    cross = new_trip(c, start="2026-10-30", end="2026-11-02")
    assert (cross["nights"], cross["subsidy"], cross["subsidy_month"], cross["cross_month"]) == (
        3,
        "240.00",
        "2026-11",
        True,
    )
    # 多给一个「要过夜」之类的字段也没有用：只看日期
    r = c.post(
        "/api/trips", json={"id": str(uuid.uuid4()), "region": "南京", "start_date": "2026-11-05", "overnight": True}
    )
    assert r.status_code == 201 and r.json()["nights"] == 0


def test_subsidy_preview_endpoint(user_a):
    c = user_a.client
    r = c.get("/api/rules/subsidy", params={"start_date": "2026-11-29", "end_date": "2026-12-02"})
    assert r.json() == {"nights": 3, "subsidy": "240.00", "subsidy_month": "2026-12", "cross_month": True}
    r = c.get("/api/rules/subsidy", params={"start_date": "2026-11-29"})
    assert r.json()["nights"] == 0
    r = c.get("/api/rules/subsidy", params={"start_date": "2026-11-29", "end_date": "2026-11-28"})
    assert r.status_code == 422 and r.json()["message"] == "返回日期不能早于出发日期"


def test_update_trip_dates_and_region_recomputes_subsidy(user_a):
    """D7：地点可改（去首尾空格）；改日期后补贴和归属月跟着变。"""
    c = user_a.client
    trip = new_trip(c, start="2026-11-27", end="2026-11-30")
    r = c.put(
        f"/api/trips/{trip['id']}",
        json={"region": " 南京江宁区 ", "start_date": "2026-11-27", "end_date": "2026-12-01"},
    )
    assert r.status_code == 200
    js = r.json()
    assert (js["region"], js["nights"], js["subsidy"], js["subsidy_month"]) == ("南京江宁区", 4, "320.00", "2026-12")
    r = c.put(f"/api/trips/{trip['id']}", json={"region": "南京", "start_date": "2026-11-27", "end_date": "2026-11-26"})
    assert r.status_code == 422
    assert c.get(f"/api/trips/{trip['id']}").json()["trip"]["end_date"] == "2026-12-01"


def test_list_and_detail_totals(user_a):
    c = user_a.client
    trip = new_trip(c, start="2026-11-10", end="2026-11-13")
    trip_entry(c, trip["id"], date="2026-11-10", amt_transport="680.00", amt_lodging="360", description="去程机票")
    trip_entry(c, trip["id"], date="2026-11-11", amt_transport="86", amt_entertain="420.5")
    trip_entry(c, trip["id"], date="2026-11-09", amt_office="0.10")  # 行程外的日子也能记（L6-9）

    detail = c.get(f"/api/trips/{trip['id']}").json()
    assert [d["date"] for d in detail["days"]] == ["2026-11-09", "2026-11-10", "2026-11-11"]
    assert [d["in_trip"] for d in detail["days"]] == [False, True, True]
    assert detail["days"][1]["totals"]["expense"] == "1040.00"
    assert detail["totals"]["amt_transport"] == "766.00"
    assert detail["totals"]["expense"] == "1546.60"
    assert detail["totals"]["subsidy"] == "240.00"
    assert detail["totals"]["total"] == "1786.60"

    listed = c.get("/api/trips").json()["trips"]
    assert len(listed) == 1 and listed[0]["entry_count"] == 3 and listed[0]["totals"]["total"] == "1786.60"


def test_design_8_19_delete_trip_cascades_entries_attachments_car_trips(user_a, files_dir):
    """第 8 节第 19 条 + L6-6：删除行程连同记账、附件（含文件）、车补一起删；删前能看到会删多少。"""
    c = user_a.client
    trip = new_trip(c)
    other = new_trip(c, region="苏州")
    e1 = trip_entry(c, trip["id"])
    e2 = trip_entry(c, trip["id"], date="2026-11-12")
    keep = trip_entry(c, other["id"])
    uploaded(c, e1["id"])
    uploaded(c, e1["id"], kind="other")
    uploaded(c, e2["id"])
    uploaded(c, keep["id"])
    car_id, toll_id = insert_car_trip(user_a.id, trip["id"])
    insert_nav(user_a.id, car_id, files_dir)
    uploaded(c, str(toll_id))  # 过路费记账上也能挂发票（L4）
    assert len(stored_files(files_dir)) == 6

    preview = c.get(f"/api/trips/{trip['id']}/delete-preview").json()
    assert preview == {"entries": 3, "attachments": 5, "car_trips": 1}

    r = c.delete(f"/api/trips/{trip['id']}")
    assert r.status_code == 200 and r.json()["deleted"] == preview
    assert c.get(f"/api/trips/{trip['id']}").status_code == 404
    assert c.get(f"/api/entries/{e1['id']}").status_code == 404
    assert c.get(f"/api/entries/{toll_id}").status_code == 404
    # 别的行程和它的附件不受影响
    assert c.get(f"/api/entries/{keep['id']}").json()["invoice_count"] == 1
    from app import db

    assert count(db.car_trips) == 0 and count(db.attachments) == 1 and count(db.entries) == 1
    assert len(stored_files(files_dir)) == 1


def test_trip_isolation(user_a, user_b):
    """用户乙读、改、删、预览用户甲的行程一律 404，甲的数据不变。"""
    trip = new_trip(user_a.client)
    body = {"region": "被改了", "start_date": "2026-11-01", "end_date": "2026-11-02"}
    for method in ("GET", "PUT", "DELETE"):
        assert_cross_user_404(user_b.client, method, f"/api/trips/{trip['id']}", json=body if method == "PUT" else None)
    assert_cross_user_404(user_b.client, "GET", f"/api/trips/{trip['id']}/delete-preview")
    assert_cross_user_404(user_b.client, "GET", "/api/entries", params={"trip_id": trip["id"]})
    assert user_a.client.get(f"/api/trips/{trip['id']}").json()["trip"]["region"] == "南京江宁"
    assert user_b.client.get("/api/trips").json()["trips"] == []


def test_trip_bad_ids_are_404(user_a):
    c = user_a.client
    for bad in ("not-a-uuid", str(uuid.uuid4())):
        assert c.get(f"/api/trips/{bad}").status_code == 404
        assert c.delete(f"/api/trips/{bad}").status_code == 404


def test_trips_require_login(client):
    assert client.get("/api/trips").status_code == 401
    assert client.post("/api/trips", json={"region": "x", "start_date": "2026-11-01"}).status_code == 401


def test_trip_files_survive_when_other_trip_deleted(user_a, files_dir):
    c = user_a.client
    a_ = new_trip(c)
    b_ = new_trip(c, region="苏州")
    ea = trip_entry(c, a_["id"])
    eb = trip_entry(c, b_["id"])
    uploaded(c, ea["id"])
    att_b = uploaded(c, eb["id"])
    c.delete(f"/api/trips/{a_['id']}")
    assert c.get(f"/api/attachments/{att_b['id']}/file").content == JPEG


def test_same_trip_id_twice_creates_one_trip(user_a):
    """新建行程用客户端 id：响应丢了再点一次「保存」只有一个行程，补贴不会算两份（PR #6 Opus 建议 1）。"""
    c = user_a.client
    body = {"id": str(uuid.uuid4()), "region": "常州", "start_date": "2026-11-20", "end_date": "2026-11-22"}
    r1 = c.post("/api/trips", json=body)
    r2 = c.post("/api/trips", json=body)
    r3 = c.post("/api/trips", json={**body, "region": "常州武进"})
    assert (r1.status_code, r2.status_code, r3.status_code) == (201, 200, 200)
    assert r1.json()["id"] == r2.json()["id"] == r3.json()["id"] == body["id"]
    assert r3.json()["region"] == "常州"  # 已有的为准，前端发现不一样再 PUT
    assert len(c.get("/api/trips").json()["trips"]) == 1
    # 同月过夜、没有记账的行程只出一行补贴
    assert c.get("/api/summary", params={"month": "2026-11"}).json()["subsidy"] == "160.00"


def test_trip_id_of_other_user_conflicts_without_leaking(user_a, user_b):
    mine = new_trip(user_a.client, region="甲的地点")
    r = user_b.client.post("/api/trips", json={"id": mine["id"], "region": "乙", "start_date": "2026-11-01"})
    assert r.status_code == 409 and set(r.json()) == {"error", "message"} and "甲的地点" not in r.text
    assert user_a.client.get(f"/api/trips/{mine['id']}").json()["trip"]["region"] == "甲的地点"
    assert user_b.client.get("/api/trips").json()["trips"] == []
    assert user_a.client.post("/api/trips", json={"region": "无 id", "start_date": "2026-11-01"}).status_code == 422
