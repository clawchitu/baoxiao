"""一行挂多张发票、金额按发票汇总（PR-N，黄总 12/1 15:06 / 15:18）。

按附件汇总的记账（amount_mode=attachments）：每张附件带类别和金额，服务端在附件每次变动的同一个事务里重算
entries.amt_*；结算、导出、统计照旧只读 amt_*。发票没金额 = 整笔待补（不进结算、生成前要确认）；凭证没金额不计入。
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa

from app import db

from .conftest import assert_cross_user_404, new_client
from .ledger_helpers import JPEG, count, insert_car_trip, local_entry, new_trip, stored_files, upload_nav

FIXTURES = Path(__file__).parent / "fixtures"
MONTH = "2026-11"


def img(tag: str) -> bytes:
    return JPEG + tag.encode() + b"\x00" * 32


def pdf(name: str) -> bytes:
    return (FIXTURES / f"invoice_real_{name}.pdf").read_bytes()


def new_entry(c, *, mode="attachments", trip_id: str | None = None, **kw) -> dict:
    body = {"id": str(uuid.uuid4()), "date": "2026-11-05", "amount_mode": mode, **kw}
    body.update({"mode": "trip", "trip_id": trip_id} if trip_id else {"mode": "local", "client": "甲公司"})
    r = c.post("/api/entries", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def put(c, entry_id: str, data: bytes, *, kind="invoice", name="发票.jpg", att_id=None, ctype="image/jpeg", **params):
    q = {"id": att_id or str(uuid.uuid4()), "kind": kind, "name": name, **params}
    return c.post(f"/api/entries/{entry_id}/attachments", params=q, content=data, headers={"Content-Type": ctype})


def put_ok(c, entry_id: str, data: bytes, **kw) -> dict:
    r = put(c, entry_id, data, **kw)
    assert r.status_code == 201, r.text
    return r.json()


def put_parsed(c, entry_id: str, name: str) -> dict:
    """前端的做法：先 /api/invoices/parse 识别，把识别出的类别、金额随上传一起提交。"""
    data = pdf(name)
    r = c.post("/api/invoices/parse", params={"name": f"{name}.pdf"}, content=data)
    assert r.status_code == 200, r.text
    p = r.json()
    return put_ok(
        c,
        entry_id,
        data,
        name=f"{name}.pdf",
        ctype="application/pdf",
        category=p["category"],
        amount=p["amount"],
        amount_source="parsed",
    )


def amounts(c, entry_id: str) -> tuple:
    js = c.get(f"/api/entries/{entry_id}").json()
    return js["amt_transport"], js["amt_lodging"], js["amt_entertain"], js["amt_office"], js["total"]


def test_acceptance_two_flights_and_lodging_in_one_entry(user_a):
    """验收：一行里 2 张机票（780、777）+ 1 张住宿（285.15）→ 交通 1557.00、住宿 285.15、合计 1842.15，
    改一张的类别两列跟着变，结算预览单据张数 = 3。"""
    c = user_a.client
    trip = new_trip(c, start="2026-11-03", end="2026-11-05")
    ent = new_entry(c, trip_id=trip["id"])
    assert ent["amount_mode"] == "attachments" and ent["pending"] is True
    air = put_parsed(c, ent["id"], "airline")
    assert (air["category"], air["amount"], air["amount_source"]) == ("amt_transport", "780.00", "parsed")
    put_parsed(c, ent["id"], "ctrip")
    lodging = put_parsed(c, ent["id"], "lodging")
    assert amounts(c, ent["id"]) == ("1557.00", "285.15", "0.00", "0.00", "1842.15")
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["pending"] is False and js["invoice_count"] == 3 and js["unpriced_count"] == 0

    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["totals"]["invoice_count"] == 3 and p["pending_entries"] == []
    assert p["totals"]["expense"] == "1842.15"

    # 改一张的类别：住宿 → 办公，两列跟着变，合计不变
    r = c.patch(f"/api/attachments/{lodging['id']}", json={"category": "amt_office"})
    assert r.status_code == 200 and r.json()["amount_source"] == "parsed"
    assert amounts(c, ent["id"]) == ("1557.00", "0.00", "0.00", "285.15", "1842.15")
    # 改金额：来源变成 manual
    r = c.patch(f"/api/attachments/{air['id']}", json={"amount": "700"})
    assert r.json()["amount"] == "700.00" and r.json()["amount_source"] == "manual"
    assert amounts(c, ent["id"])[0] == "1477.00"
    # 删一张：那一列减掉
    assert c.delete(f"/api/attachments/{air['id']}").status_code == 204
    assert amounts(c, ent["id"]) == ("777.00", "0.00", "0.00", "285.15", "1062.15")


def test_uploading_in_several_rounds_gives_same_result(user_a):
    """分几次传、和一次传结果一样；同一个附件 id 重传不重复计。"""
    c = user_a.client
    ent = new_entry(c)
    air = put_parsed(c, ent["id"], "airline")
    assert amounts(c, ent["id"])[0] == "780.00"
    put_parsed(c, ent["id"], "ctrip")
    put_parsed(c, ent["id"], "lodging")
    # 同一个 id 再传一次（上次的响应丢了）：200，返回那条，金额不重复
    again = {"att_id": air["id"], "ctype": "application/pdf"}
    r = put(c, ent["id"], pdf("airline"), **again, category="amt_transport", amount="780")
    assert r.status_code == 200
    assert amounts(c, ent["id"]) == ("1557.00", "285.15", "0.00", "0.00", "1842.15")
    # 重传带的类别 / 金额不一样：不改存着的（用户的改动只走 PATCH，Codex 第 1 轮必须修 2）
    r = put(c, ent["id"], pdf("airline"), **again, category="amt_office", amount="10")
    assert r.status_code == 200 and (r.json()["category"], r.json()["amount"]) == ("amt_transport", "780.00")
    assert amounts(c, ent["id"]) == ("1557.00", "285.15", "0.00", "0.00", "1842.15")
    assert count(db.attachments) == 3


def test_invoice_without_amount_is_red_and_pending(user_a):
    """认不出金额的发票：附件没金额，整笔待补（不进结算、生成要确认），补上金额后进结算。"""
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("a"), category="amt_lodging", amount="285.15")
    blank = put_ok(c, ent["id"], img("b"))  # 发票，没带金额
    assert blank["amount"] is None and blank["kind"] == "invoice"
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["pending"] is True and js["unpriced_count"] == 1 and js["total"] == "285.15"

    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert [x["id"] for x in p["pending_entries"]] == [ent["id"]]
    assert p["rows"] == [] and p["totals"]["invoice_count"] == 0
    assert c.get("/api/summary", params={"month": MONTH}).json()["pending_count"] == 1
    r = c.post(f"/api/settle/{MONTH}/generate", json={"id": str(uuid.uuid4()), "remark": ""})
    assert r.status_code == 409 and r.json()["error"] == "pending_entries"

    r = c.patch(f"/api/attachments/{blank['id']}", json={"amount": "12.5", "category": "amt_office"})
    assert r.status_code == 200
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["pending"] is False and js["unpriced_count"] == 0 and js["total"] == "297.65"
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["pending_entries"] == [] and p["totals"]["invoice_count"] == 2

    # 清空金额：又是待补；发票改成凭证：凭证没金额不计入、不算待补
    c.patch(f"/api/attachments/{blank['id']}", json={"amount": ""})
    assert c.get(f"/api/entries/{ent['id']}").json()["unpriced_count"] == 1
    c.patch(f"/api/attachments/{blank['id']}", json={"kind": "other"})
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["pending"] is False and js["unpriced_count"] == 0 and js["total"] == "285.15"


def test_totals_on_pages_skip_pending(user_a, fake_clock):
    """行程页、记账列表、首页「已记」和结算同一口径：待补的那笔（有一张发票没金额）不算进金额和张数，只报笔数。"""
    c = user_a.client
    trip = new_trip(c, start="2026-11-28", end="2026-12-02")  # 今天 11/30 在行程里
    done = new_entry(c, trip_id=trip["id"], date="2026-11-29")
    put_ok(c, done["id"], img("a"), category="amt_lodging", amount="285.15")
    half = new_entry(c, trip_id=trip["id"], date="2026-11-29")
    put_ok(c, half["id"], img("b"), category="amt_transport", amount="780")
    put_ok(c, half["id"], img("c"))  # 这张没金额：整笔待补

    t = c.get(f"/api/trips/{trip['id']}").json()
    assert (t["totals"]["expense"], t["totals"]["invoice_count"], t["totals"]["pending_count"]) == ("285.15", 1, 1)
    assert [d["totals"]["expense"] for d in t["days"]] == ["285.15"]
    assert {e["id"]: e["pending"] for e in t["days"][0]["entries"]} == {done["id"]: False, half["id"]: True}
    (listed,) = [x for x in c.get("/api/trips").json()["trips"] if x["id"] == trip["id"]]
    assert (listed["totals"]["expense"], listed["totals"]["pending_count"]) == ("285.15", 1)
    led = c.get("/api/entries", params={"month": MONTH}).json()
    assert (led["totals"]["expense"], led["totals"]["pending_count"]) == ("285.15", 1)
    home = c.get("/api/summary", params={"month": MONTH}).json()
    assert [x["expense_total"] for x in home["ongoing"]] == ["285.15"]
    assert home["pending_count"] == 1


def test_voucher_amount_optional(user_a):
    """凭证（照片、截图）：填了金额和类别就计入对应列；不填不计入、不标红。"""
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("pay"), kind="other")
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["unpriced_count"] == 0 and js["pending"] is True  # 四项都是 0：照旧是待补
    put_ok(c, ent["id"], img("taxi"), kind="other", category="amt_transport", amount="35")
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert js["pending"] is False and js["amt_transport"] == "35.00" and js["invoice_count"] == 0


def test_amount_validation(user_a):
    c = user_a.client
    ent = new_entry(c)
    for raw in ("-1", "1.005", "１２", "abc", "123456789"):
        r = put(c, ent["id"], img(raw), category="amt_office", amount=raw)
        assert r.status_code == 422, raw
    r = put(c, ent["id"], img("x"), amount="12")  # 有金额没类别
    assert r.status_code == 422 and r.json()["fields"] == ["category"]
    r = put(c, ent["id"], img("y"), category="amt_food", amount="12")
    assert r.status_code == 422
    assert count(db.attachments) == 0
    att = put_ok(c, ent["id"], img("z"), category="amt_office", amount="1")
    assert c.patch(f"/api/attachments/{att['id']}", json={"amount": "1.001"}).status_code == 422
    assert c.patch(f"/api/attachments/{att['id']}", json={"category": "nope"}).status_code == 422
    assert amounts(c, att["entry_id"])[3] == "1.00"


def test_sum_too_large_rolls_back(user_a):
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("a"), category="amt_office", amount="99999999")
    r = put(c, ent["id"], img("b"), category="amt_office", amount="1")
    assert r.status_code == 422
    assert count(db.attachments) == 1 and amounts(c, ent["id"])[3] == "99999999.00"


def test_duplicate_invoice_in_same_entry_blocked(user_a):
    """同一笔里同号的发票不让传第二张（409）；别的记账里有同号的只提示（parse 的 duplicate），照样能传。"""
    c = user_a.client
    ent = new_entry(c)
    put_parsed(c, ent["id"], "lodging")
    r = put(c, ent["id"], pdf("lodging"), name="again.pdf", ctype="application/pdf", category="amt_lodging", amount="1")
    assert r.status_code == 409 and r.json()["error"] == "duplicate_invoice"
    assert amounts(c, ent["id"])[1] == "285.15" and count(db.attachments) == 1
    other = new_entry(c)
    r = c.post("/api/invoices/parse", params={"name": "a.pdf"}, content=pdf("lodging"))
    assert r.json()["duplicate"]["entry_id"] == ent["id"]
    put_parsed(c, other["id"], "lodging")


def test_create_and_update_ignore_amounts_in_attachments_mode(user_a):
    """按附件汇总的记账：建和改时请求体里的金额一律不看（只由附件来）；改的时候不带 amount_mode 就不换模式
    （切换见 test_amount_toggle.py，PR-P）。"""
    c = user_a.client
    ent = new_entry(c, amt_office="99")
    assert ent["amt_office"] == "0.00" and ent["pending"] is True
    put_ok(c, ent["id"], img("a"), category="amt_lodging", amount="100")
    body = {"mode": "local", "client": "乙公司", "date": "2026-11-06", "amt_office": "5"}
    r = c.put(f"/api/entries/{ent['id']}", json=body)
    assert r.status_code == 200
    js = r.json()
    assert js["client"] == "乙公司" and js["amount_mode"] == "attachments"
    assert (js["amt_lodging"], js["amt_office"], js["total"]) == ("100.00", "0.00", "100.00")
    # 同一个 id 重试建记账：返回那笔，金额还是汇总的
    again = c.post("/api/entries", json={**body, "id": ent["id"], "amount_mode": "attachments"})
    assert again.status_code == 200 and again.json()["total"] == "100.00"


def test_manual_entries_unchanged(user_a):
    """手填金额的记账（旧数据、「自动计算」关着的）：照旧手填，传附件、改附件的金额都不改这一笔的金额。
    附件自己的类别和金额照记（PR-P：切回自动时按它们重算），只是不计入。"""
    c = user_a.client
    ent = local_entry(c, amt_entertain="50.00")
    assert ent["amount_mode"] == "manual"
    att = put_ok(c, ent["id"], img("a"), category="amt_office", amount="10")
    assert (att["amount"], att["category"]) == ("10.00", "amt_office")
    put_ok(c, ent["id"], img("b"))  # 没金额的发票：手填记账不算待补
    js = c.get(f"/api/entries/{ent['id']}").json()
    assert (js["amt_entertain"], js["total"], js["pending"], js["unpriced_count"]) == ("50.00", "50.00", False, 0)
    r = c.patch(f"/api/attachments/{att['id']}", json={"amount": "12", "category": "amt_office"})
    assert r.status_code == 200 and r.json()["amount"] == "12.00"
    assert amounts(c, ent["id"])[4] == "50.00"
    assert c.patch(f"/api/attachments/{att['id']}", json={"kind": "other"}).status_code == 200
    body = {"mode": "local", "client": "甲", "date": "2026-11-05", "amt_office": "7", "amount_mode": "manual"}
    r = c.put(f"/api/entries/{ent['id']}", json=body)
    assert r.json()["total"] == "7.00"
    assert c.delete(f"/api/attachments/{att['id']}").status_code == 204
    assert amounts(c, ent["id"])[4] == "7.00"


def test_toll_entry_and_nav_untouched(user_a):
    """过路费记账是手填的：传发票带金额也不改它；导航截图不能记金额。"""
    c = user_a.client
    cid, toll = insert_car_trip(user_a.id, None)
    before = amounts(c, str(toll))
    put_ok(c, str(toll), img("t"), category="amt_transport", amount="999")
    assert amounts(c, str(toll)) == before
    nav = upload_nav(c, str(cid)).json()
    r = c.patch(f"/api/attachments/{nav['id']}", json={"amount": "1", "category": "amt_office"})
    assert r.status_code == 409


def test_cancelled_attachment_id_cannot_be_uploaded(user_a):
    """去掉一张没传上的：删除先到（404，记下取消标记），那次上传后到 → 409 cancelled，不入库、不计金额。"""
    c = user_a.client
    ent = new_entry(c)
    aid = str(uuid.uuid4())
    assert c.delete(f"/api/attachments/{aid}").status_code == 404
    r = put(c, ent["id"], img("late"), att_id=aid, category="amt_office", amount="10")
    assert r.status_code == 409 and r.json()["error"] == "cancelled"
    assert count(db.attachments) == 0 and amounts(c, ent["id"])[4] == "0.00"
    # 传上了再删：同一个 id 不能再传回来
    att = put_ok(c, ent["id"], img("a"), category="amt_office", amount="10")
    assert c.delete(f"/api/attachments/{att['id']}").status_code == 204
    assert put(c, ent["id"], img("a"), att_id=att["id"], category="amt_office", amount="10").status_code == 409
    assert amounts(c, ent["id"])[4] == "0.00"


def test_cancel_check_at_insert(user_a, monkeypatch):
    """删除在上传收文件期间到达（过了预检）：入库时照样查到取消标记，409，文件也删掉。"""
    from app.routes import attachments as mod

    c = user_a.client
    ent = new_entry(c)
    aid = str(uuid.uuid4())
    real = mod._precheck

    def precheck_then_delete(*a, **k):
        out = real(*a, **k)
        assert new_client_for(user_a).delete(f"/api/attachments/{aid}").status_code == 404
        return out

    monkeypatch.setattr(mod, "_precheck", precheck_then_delete)
    r = put(c, ent["id"], img("x"), att_id=aid, category="amt_office", amount="10")
    assert r.status_code == 409 and r.json()["error"] == "cancelled"
    assert count(db.attachments) == 0


def new_client_for(user):
    c = new_client()
    c.cookies.update(user.client.cookies)
    return c


def test_isolation(user_a, user_b):
    c = user_a.client
    ent = new_entry(c)
    att = put_ok(c, ent["id"], img("a"), category="amt_office", amount="10")
    assert_cross_user_404(user_b.client, "PATCH", f"/api/attachments/{att['id']}", json={"amount": "1"})
    assert_cross_user_404(user_b.client, "DELETE", f"/api/attachments/{att['id']}")
    assert put(user_b.client, ent["id"], img("b"), category="amt_office", amount="1").status_code == 404
    assert amounts(c, ent["id"])[3] == "10.00"
    # 乙删过甲的附件 id（404、乙自己的取消标记）不挡甲
    assert c.patch(f"/api/attachments/{att['id']}", json={"amount": "11"}).status_code == 200


def test_concurrent_changes_end_consistent(user_a):
    """同一笔并发传 10 张、同时改和删：最后 amt_* = 库里附件之和，不死锁、不 500。"""
    c = user_a.client
    ent = new_entry(c)
    first = [put_ok(c, ent["id"], img(f"f{i}"), category="amt_office", amount="1") for i in range(3)]
    barrier = threading.Barrier(13, timeout=10)

    def up(i):
        cl = new_client_for(user_a)
        barrier.wait()
        return put(cl, ent["id"], img(f"c{i}"), category="amt_transport", amount=f"{i + 1}.10").status_code

    def patch(att):
        cl = new_client_for(user_a)
        barrier.wait()
        return cl.patch(f"/api/attachments/{att['id']}", json={"amount": "2", "category": "amt_lodging"}).status_code

    def delete(att):
        cl = new_client_for(user_a)
        barrier.wait()
        return cl.delete(f"/api/attachments/{att['id']}").status_code

    with ThreadPoolExecutor(13) as ex:
        futs = [ex.submit(up, i) for i in range(10)]
        futs += [ex.submit(patch, first[0]), ex.submit(patch, first[1]), ex.submit(delete, first[2])]
        codes = [f.result() for f in futs]
    assert codes == [201] * 10 + [200, 200, 204]
    # 10 张交通 1.10 … 10.10 = 56.00；两张住宿 2 + 2
    assert amounts(c, ent["id"]) == ("56.00", "4.00", "0.00", "0.00", "60.00")


def test_upload_and_delete_entry_concurrently(user_a):
    """传附件和删这笔同时：不死锁、不 500（要么传上后跟着删，要么 404）。"""
    c = user_a.client
    for _ in range(3):
        ent = new_entry(c)
        barrier = threading.Barrier(2, timeout=10)

        def up(eid=ent["id"], barrier=barrier):
            cl = new_client_for(user_a)
            barrier.wait()
            return put(cl, eid, img("u"), category="amt_office", amount="1").status_code

        def rm(eid=ent["id"], barrier=barrier):
            cl = new_client_for(user_a)
            barrier.wait()
            return cl.delete(f"/api/entries/{eid}").status_code

        with ThreadPoolExecutor(2) as ex:
            a, b = ex.submit(up), ex.submit(rm)
            assert a.result() in (201, 404) and b.result() == 204
    assert count(db.attachments) == 0


@pytest.mark.parametrize("data", [b"%PDF-1.4\n%%EOF\n"])
def test_unparsable_pdf_still_uploads_without_amount(user_a, data):
    c = user_a.client
    ent = new_entry(c)
    att = put_ok(c, ent["id"], data, name="x.pdf", ctype="application/pdf")
    assert att["invoice_no"] is None and att["amount"] is None
    assert c.get(f"/api/entries/{ent['id']}").json()["unpriced_count"] == 1


def test_late_same_id_upload_does_not_undo_patch(user_a, monkeypatch):
    """Codex 第 1 轮必须修 2 的复现：同一个 id 的两次上传都带交通 100，慢的那次过了预检还没写库；
    快的那次存上，用户再 PATCH 成住宿 200；最后放行慢的 → 还是住宿 200（快速重传那条路也一样）。"""
    from app.routes import attachments as mod

    c = user_a.client
    ent = new_entry(c)
    aid = str(uuid.uuid4())
    old = {"att_id": aid, "category": "amt_transport", "amount": "100"}
    put_ok(c, ent["id"], img("a"), **old)
    r = c.patch(f"/api/attachments/{aid}", json={"category": "amt_lodging", "amount": "200"})
    assert r.status_code == 200
    real = mod._precheck
    # 慢的那次：预检时这个 id 还没有（返回「没有」），写库时撞上快的那条
    monkeypatch.setattr(mod, "_precheck", lambda *a, **k: (None, {**real(*a, **k)[1]}))
    r = put(c, ent["id"], img("a"), **old)
    assert r.status_code == 200 and (r.json()["category"], r.json()["amount"]) == ("amt_lodging", "200.00")
    monkeypatch.setattr(mod, "_precheck", real)
    r = put(c, ent["id"], img("a"), **old, kind="other")  # 快速重传（预检就查到了）
    assert r.status_code == 200 and (r.json()["kind"], r.json()["amount"]) == ("invoice", "200.00")
    assert amounts(c, ent["id"]) == ("0.00", "200.00", "0.00", "0.00", "200.00")
    assert count(db.attachments) == 1


def plan_item(category="amt_transport", amount="100", kind="invoice", att_id=None) -> dict:
    return {
        "id": att_id or str(uuid.uuid4()),
        "kind": kind,
        "orig_name": "票.jpg",
        "category": category,
        "amount": amount,
    }


def entry_state(c, entry_id: str) -> tuple:
    js = c.get(f"/api/entries/{entry_id}").json()
    return js["uploading_count"], js["pending"], js["pending_reason"], js["total"], js["invoice_count"]


def test_planned_attachments_close_before_upload_stays_pending(user_a, fake_clock):
    """Codex 第 2 轮必须修 1：保存记账时把要传的附件登记在同一个事务里；保存完、还没开始传就关页面，
    这一笔也是待补「附件没传完」，结算（预览、生成 409）、首页、行程页都不按一部分算；文件都传上来才算。"""
    c = user_a.client
    assert (
        c.put("/api/me/header", json={"name": "张三", "dept": "销售部", "title": "", "phone_display": ""}).status_code
        == 200
    )
    trip = new_trip(c, start="2026-11-28", end="2026-12-02")
    one, two = plan_item(amount="100"), plan_item(amount="200")
    ent = new_entry(c, trip_id=trip["id"], date="2026-11-29", planned_attachments=[one, two])
    assert (ent["uploading_count"], ent["pending_reason"], ent["total"]) == (2, "uploading", "300.00")
    got = c.get(f"/api/entries/{ent['id']}").json()["attachments"]
    assert [(x["id"], x["status"], x["amount"]) for x in got] == [
        (one["id"], "uploading", "100.00"),
        (two["id"], "uploading", "200.00"),
    ]
    assert c.get(f"/api/attachments/{one['id']}/file").status_code == 404  # 还没有文件

    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert [(x["id"], x["reason"]) for x in p["pending_entries"]] == [(ent["id"], "uploading")]
    assert p["rows"] == [] and p["totals"]["invoice_count"] == 0
    r = c.post(f"/api/settle/{MONTH}/generate", json={"id": str(uuid.uuid4()), "remark": ""})
    assert r.status_code == 409 and r.json()["error"] == "pending_entries"
    t = c.get(f"/api/trips/{trip['id']}").json()["totals"]
    assert (t["expense"], t["pending_count"], t["invoice_count"]) == ("0.00", 1, 0)
    home = c.get("/api/summary", params={"month": MONTH}).json()
    assert (home["pending_count"], [x["expense_total"] for x in home["ongoing"]]) == (1, ["0.00"])

    # 传上一张：还差一张，照旧待补
    r = put(c, ent["id"], img("a"), att_id=one["id"], category="amt_transport", amount="100")
    assert r.status_code == 201 and r.json()["status"] == "stored"
    assert entry_state(c, ent["id"]) == (1, True, "uploading", "300.00", 1)
    put_ok(c, ent["id"], img("b"), att_id=two["id"])
    assert entry_state(c, ent["id"]) == (0, False, None, "300.00", 2)
    # 重试建记账（上次响应丢了）带同样的登记：不重复、不变回待补
    r = c.post(
        "/api/entries",
        json={
            **{k: ent[k] for k in ("id", "mode", "trip_id", "date")},
            "amount_mode": "attachments",
            "planned_attachments": [one, two],
        },
    )
    assert r.status_code == 200 and r.json()["uploading_count"] == 0
    assert count(db.attachments) == 2


def test_two_tabs_and_files_added_mid_upload_no_early_clear(user_a):
    """Codex 第 2 轮必须修 2：两个标签页各自登记自己的附件；一个传完不会让还在传的另一个「提前完成」；
    上传途中又选的文件开始传之前先登记，这一笔又算没传完。没有可被覆盖的计数。"""
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("old"), category="amt_office", amount="10")
    a1, b1 = plan_item(amount="100"), plan_item(amount="200")
    tab_b = new_client_for(user_a)
    assert c.post(f"/api/entries/{ent['id']}/planned-attachments", json={"items": [a1]}).status_code == 200
    assert tab_b.post(f"/api/entries/{ent['id']}/planned-attachments", json={"items": [b1]}).status_code == 200
    put_ok(c, ent["id"], img("a1"), att_id=a1["id"])
    assert entry_state(c, ent["id"])[:3] == (1, True, "uploading")  # 乙那张还在路上
    # 甲又选了一张：先登记再传
    a2 = plan_item(category="amt_lodging", amount="5")
    c.post(f"/api/entries/{ent['id']}/planned-attachments", json={"items": [a2]})
    put_ok(c, ent["id"], img("a2"), att_id=a2["id"])
    assert entry_state(c, ent["id"])[:2] == (1, True)
    put_ok(tab_b, ent["id"], img("b1"), att_id=b1["id"])
    assert entry_state(c, ent["id"]) == (0, False, None, "315.00", 4)
    # 再登记一次已传上的（重试）：什么都不变
    c.post(f"/api/entries/{ent['id']}/planned-attachments", json={"items": [a1]})
    assert entry_state(c, ent["id"])[:2] == (0, False)


def test_edit_fields_during_upload_then_close_keeps_edit(user_a):
    """Codex 第 2 轮必须修 3：传的过程中改了类别 / 金额（PATCH 改的是登记的那一行），然后关页面：
    改动在、这一笔照旧待补；文件后来传上（带的还是旧参数）也不改登记行上的字段。"""
    c = user_a.client
    item = plan_item(category="amt_transport", amount="100")
    ent = new_entry(c, planned_attachments=[item])
    r = c.patch(f"/api/attachments/{item['id']}", json={"category": "amt_lodging", "amount": "200"})
    assert r.status_code == 200 and r.json()["status"] == "uploading"
    assert amounts(c, ent["id"]) == ("0.00", "200.00", "0.00", "0.00", "200.00")
    assert entry_state(c, ent["id"])[:2] == (1, True)
    r = put(c, ent["id"], img("x"), att_id=item["id"], category="amt_transport", amount="100", kind="other")
    assert r.status_code == 201
    assert (r.json()["kind"], r.json()["category"], r.json()["amount"]) == ("invoice", "amt_lodging", "200.00")
    assert amounts(c, ent["id"]) == ("0.00", "200.00", "0.00", "0.00", "200.00")
    assert entry_state(c, ent["id"])[:2] == (0, False)


def test_cross_tab_retry_does_not_overwrite(user_a):
    """Codex 第 2 轮必须修 4（服务端这一半）：甲传上了没收到响应，乙改了金额，甲用同一个 id 重试——拿回的是乙改过的，
    库里不变。客户端传完不再比对、不再 PATCH（uploadQueue 里去掉了 ensureFields），改动只由用户在那一行上发 PATCH。"""
    c = user_a.client
    item = plan_item(amount="100")
    ent = new_entry(c, planned_attachments=[item])
    put_ok(c, ent["id"], img("x"), att_id=item["id"])
    assert new_client_for(user_a).patch(f"/api/attachments/{item['id']}", json={"amount": "150"}).status_code == 200
    r = put(c, ent["id"], img("x"), att_id=item["id"], category="amt_transport", amount="100")
    assert r.status_code == 200 and r.json()["amount"] == "150.00"
    assert amounts(c, ent["id"])[4] == "150.00"


def test_abandon_uploads(user_a, files_dir):
    """「先不传了」：给了 id 就去掉这几张（传没传上都去掉、记取消标记，迟到的上传 409）；不给 id 去掉所有还没传完的。"""
    c = user_a.client
    keep, lost, never, other_tab = (plan_item(amount=x) for x in ("10", "20", "30", "40"))
    ent = new_entry(c, planned_attachments=[keep, lost, never, other_tab])
    put_ok(c, ent["id"], img("k"), att_id=keep["id"])
    put_ok(c, ent["id"], img("l"), att_id=lost["id"])  # 其实存上了，客户端没收到响应
    r = c.post(f"/api/entries/{ent['id']}/abandon-uploads", json={"ids": [lost["id"], never["id"]]})
    assert r.status_code == 200 and (r.json()["uploading_count"], r.json()["total"]) == (1, "50.00")
    assert put(c, ent["id"], img("n"), att_id=never["id"]).json()["error"] == "cancelled"
    assert len(stored_files(files_dir)) == 1
    # 不给 id：去掉别的标签页、上次留下的没传完的
    r = c.post(f"/api/entries/{ent['id']}/abandon-uploads", json={})
    assert (r.json()["uploading_count"], r.json()["pending"], r.json()["total"]) == (0, False, "10.00")
    assert [x["id"] for x in c.get(f"/api/entries/{ent['id']}").json()["attachments"]] == [keep["id"]]


def test_planned_validation_and_isolation(user_a, user_b):
    c = user_a.client
    ent = new_entry(c)
    url = f"/api/entries/{ent['id']}"
    assert (
        c.post(f"{url}/planned-attachments", json={"items": [plan_item(category=None, amount="5")]}).status_code == 422
    )
    assert c.post(f"{url}/planned-attachments", json={"items": [plan_item() for _ in range(51)]}).status_code == 422
    assert_cross_user_404(user_b.client, "POST", f"{url}/planned-attachments", json={"items": [plan_item()]})
    assert_cross_user_404(user_b.client, "POST", f"{url}/abandon-uploads", json={})
    # 乙拿甲的附件 id 登记到自己的记账上：409，不动甲的
    att = put_ok(c, ent["id"], img("a"), category="amt_office", amount="10")
    mine_b = new_entry(user_b.client)
    r = user_b.client.post(
        f"/api/entries/{mine_b['id']}/planned-attachments", json={"items": [plan_item(att_id=att["id"])]}
    )
    assert r.status_code == 409
    # 同一个 id 登记到自己的另一笔：409
    other = new_entry(c)
    assert (
        c.post(
            f"/api/entries/{other['id']}/planned-attachments", json={"items": [plan_item(att_id=att["id"])]}
        ).status_code
        == 409
    )
    assert amounts(c, ent["id"])[3] == "10.00"
    # 手填的记账也能登记（附件上记着金额但不计入，PR-P），一样待补到传完
    man = new_entry(c, mode="manual", amt_office="10", planned_attachments=[plan_item()])
    js = c.get(f"/api/entries/{man['id']}").json()
    assert (js["pending_reason"], js["amt_office"], js["attachments"][0]["amount"]) == ("uploading", "10.00", "100.00")


def test_plan_upload_abandon_concurrently_stay_consistent(user_a):
    """登记、上传、放弃、PATCH 同时打到同一笔：不死锁、不 500；最后 uploading_count = 库里 uploading 行数，
    金额 = 库里各附件金额之和（派生值都在锁着记账时按行重算）。"""
    c = user_a.client
    ent = new_entry(c)
    planned = [plan_item(amount=str(i + 1)) for i in range(6)]
    c.post(f"/api/entries/{ent['id']}/planned-attachments", json={"items": planned})
    barrier = threading.Barrier(10, timeout=10)

    def run(i, barrier=barrier):
        cl = new_client_for(user_a)
        barrier.wait()
        if i < 6:
            return put(cl, ent["id"], img(f"p{i}"), att_id=planned[i]["id"]).status_code
        if i < 8:
            return cl.post(
                f"/api/entries/{ent['id']}/planned-attachments", json={"items": [plan_item(amount="7")]}
            ).status_code
        if i == 8:
            return cl.post(f"/api/entries/{ent['id']}/abandon-uploads", json={"ids": [planned[0]["id"]]}).status_code
        return cl.patch(f"/api/attachments/{planned[1]['id']}", json={"amount": "50"}).status_code

    with ThreadPoolExecutor(10) as ex:
        codes = list(ex.map(run, range(10)))
    assert all(x in (200, 201, 409) for x in codes), codes
    with db.tx() as conn:
        rows = conn.execute(sa.select(db.attachments).where(db.attachments.c.entry_id == uuid.UUID(ent["id"]))).all()
        e = conn.execute(sa.select(db.entries).where(db.entries.c.id == uuid.UUID(ent["id"]))).one()
    assert e.uploading_count == sum(1 for x in rows if x.status == "uploading")
    assert e.amt_transport == sum((x.amount for x in rows if x.amount is not None), Decimal(0))
    assert planned[0]["id"] not in {str(x.id) for x in rows}
