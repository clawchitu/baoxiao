"""每一笔的「自动计算」开关（PR-P，黄总 12/5）：PUT 带 amount_mode 切换手填（manual）/ 按票汇总（attachments）。

关掉自动 = 四个框手填，票只当附件（照样计张数、查重、打包），没金额的票不让这一笔待补；
切回自动在同一个事务里按每张票重算。过路费不能切。
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import db, ledger

from .conftest import assert_cross_user_404
from .ledger_helpers import count, insert_car_trip
from .test_entry_invoices import (
    amounts,
    entry_state,
    img,
    new_client_for,
    new_entry,
    pdf,
    plan_item,
    put,
    put_ok,
    put_parsed,
)

MONTH = "2026-11"
BASE = {"mode": "local", "client": "甲公司", "date": "2026-11-05"}


def switch(c, entry_id, mode, base=None, **amts):
    """切换：base_mode 不给就按库里现在的（页面刚打开）"""
    base = base or detail(c, entry_id)["amount_mode"]
    return c.put(f"/api/entries/{entry_id}", json={**BASE, "amount_mode": mode, "base_mode": base, **amts})


def detail(c, entry_id):
    return c.get(f"/api/entries/{entry_id}").json()


def test_auto_to_manual_keeps_invoices_but_not_pending(user_a):
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("a"), category="amt_lodging", amount="100")
    put_ok(c, ent["id"], img("b"))  # 发票没金额：自动模式下待补
    assert entry_state(c, ent["id"])[1:3] == (True, "unpriced")

    r = switch(c, ent["id"], "manual", amt_lodging="100", amt_office="5.5")
    assert r.status_code == 200, r.text
    js = detail(c, ent["id"])
    assert js["amount_mode"] == "manual"
    assert (js["amt_lodging"], js["amt_office"], js["total"]) == ("100.00", "5.50", "105.50")
    assert (js["pending"], js["unpriced_count"], js["invoice_count"]) == (False, 0, 2)
    # 每张票的类别和金额留着（切回自动时还在）
    kept = [(a["category"], a["amount"]) for a in js["attachments"]]
    assert ("amt_lodging", "100.00") in kept and len(kept) == 2

    # 手填模式下：再传没金额的票也不待补；同一笔里同号的发票照样拦；结算单据张数照样数
    put_ok(c, ent["id"], img("c"))
    put_parsed(c, ent["id"], "lodging")
    again = put(c, ent["id"], pdf("lodging"), name="again.pdf", ctype="application/pdf")
    assert again.status_code == 409 and again.json()["error"] == "duplicate_invoice"
    js = detail(c, ent["id"])
    assert (js["total"], js["pending"], js["invoice_count"]) == ("105.50", False, 4)
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert p["totals"]["office"] == "5.50" and p["totals"]["invoice_count"] == 4

    # 手填的校验和原来一样；四项都空 = 待补（没金额）
    bad = switch(c, ent["id"], "manual", amt_office="1.234")
    assert bad.status_code == 422 and bad.json()["fields"] == ["amt_office"]
    assert switch(c, ent["id"], "manual").json()["pending"] is True
    assert entry_state(c, ent["id"])[2] == "no_amount"


def test_manual_to_auto_recomputes_in_same_tx(user_a):
    c = user_a.client
    ent = new_entry(c, mode="manual", amt_entertain="999")
    put_ok(c, ent["id"], img("a"), category="amt_transport", amount="12.5")
    put_parsed(c, ent["id"], "lodging")  # 识别出 285.15 住宿
    assert amounts(c, ent["id"])[4] == "999.00"

    r = switch(c, ent["id"], "attachments", amt_entertain="999")
    assert r.status_code == 200, r.text
    js = r.json()
    assert js["amount_mode"] == "attachments" and js["pending"] is False
    assert amounts(c, ent["id"]) == ("12.50", "285.15", "0.00", "0.00", "297.65")
    # 再传一张没金额的发票：自动模式下又是待补
    put_ok(c, ent["id"], img("b"))
    assert entry_state(c, ent["id"])[1:3] == (True, "unpriced")
    # 来回切：手填的数由请求体给，切回来又按票算
    assert switch(c, ent["id"], "manual", amt_office="1").json()["total"] == "1.00"
    assert switch(c, ent["id"], "attachments").json()["total"] == "297.65"


def test_manual_with_uploading_rows_stays_pending(user_a):
    """手动模式下没传完的附件仍让这一笔待补（没传完就是没传完），金额不受它影响。"""
    c = user_a.client
    ent = new_entry(c, mode="manual", amt_office="30")
    body = {**BASE, "amount_mode": "manual", "amt_office": "30", "planned_attachments": [plan_item(amount="100")]}
    r = c.put(f"/api/entries/{ent['id']}", json=body)
    assert r.status_code == 200, r.text
    assert entry_state(c, ent["id"])[:4] == (1, True, "uploading", "30.00")
    # 带着没传完的切回自动：按票算（登记的 100 交通也算进去），仍是待补「没传完」
    r = c.put(f"/api/entries/{ent['id']}", json={**BASE, "amount_mode": "attachments", "base_mode": "manual"})
    assert entry_state(c, ent["id"])[:4] == (1, True, "uploading", "100.00")


def test_create_manual_with_planned_keeps_amounts(user_a):
    """「自动计算」关着时新记一笔：手填的四项是金额，登记的附件带着识别的类别和金额（不计入）。"""
    c = user_a.client
    body = {
        "id": str(uuid.uuid4()),
        **BASE,
        "amount_mode": "manual",
        "amt_transport": "50",
        "planned_attachments": [plan_item(category="amt_lodging", amount="300")],
    }
    r = c.post("/api/entries", json=body)
    assert r.status_code == 201, r.text
    js = detail(c, r.json()["id"])
    assert (js["total"], js["uploading_count"]) == ("50.00", 1)
    assert [(a["category"], a["amount"]) for a in js["attachments"]] == [("amt_lodging", "300.00")]


def test_toll_cannot_switch_and_isolation(user_a, user_b):
    c = user_a.client
    _, toll = insert_car_trip(user_a.id, None)
    before = amounts(c, str(toll))
    r = c.put(f"/api/entries/{toll}", json={**BASE, "amount_mode": "attachments"})
    assert r.status_code == 409 and r.json()["error"] == "car_toll"
    assert amounts(c, str(toll)) == before and detail(c, str(toll))["amount_mode"] == "manual"
    ent = new_entry(c)
    assert_cross_user_404(user_b.client, "PUT", f"/api/entries/{ent['id']}", json={**BASE, "amount_mode": "manual"})
    assert detail(c, ent["id"])["amount_mode"] == "attachments"


def test_switch_while_uploading_concurrently_consistent(user_a):
    """切换和传附件、改附件同时来：不死锁、不 500；最后切回自动时 amt_* = 库里附件之和。"""
    c = user_a.client
    ent = new_entry(c)
    first = [put_ok(c, ent["id"], img(f"f{i}"), category="amt_office", amount="1") for i in range(2)]
    barrier = threading.Barrier(9, timeout=10)

    def up(i):
        cl = new_client_for(user_a)
        barrier.wait()
        return put(cl, ent["id"], img(f"c{i}"), category="amt_transport", amount="2").status_code

    def toggle(mode):
        cl = new_client_for(user_a)
        barrier.wait()
        # 三个页面都是在自动模式下打开的：先到的那个切成功，后面按旧模式填的 409（不按旧页面覆盖）
        return switch(cl, ent["id"], mode, base="attachments", amt_entertain="7").status_code

    def patch(att):
        cl = new_client_for(user_a)
        barrier.wait()
        return cl.patch(f"/api/attachments/{att['id']}", json={"amount": "3"}).status_code

    with ThreadPoolExecutor(9) as ex:
        futs = [ex.submit(up, i) for i in range(5)]
        futs += [ex.submit(toggle, "manual"), ex.submit(toggle, "attachments"), ex.submit(toggle, "manual")]
        futs += [ex.submit(patch, first[0])]
        codes = [f.result() for f in futs]
    assert codes[:5] == [201] * 5 and codes[8] == 200
    assert set(codes[5:8]) <= {200, 409} and 200 in codes[5:8]
    assert count(db.attachments) == 7
    assert switch(c, ent["id"], "attachments").status_code == 200
    # 5 张交通 2 = 10；办公 3 + 1 = 4
    assert amounts(c, ent["id"]) == ("10.00", "0.00", "0.00", "4.00", "14.00")


def test_put_checks_base_mode(user_a):
    """PR #20 Codex 第 2 轮必须修 2：PUT 带页面打开时看到的模式（base_mode），和库里的不一样 409、什么都不写；
    四项只在请求明确是 manual、base 对得上时写。"""
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("a"), category="amt_lodging", amount="100")
    eid = ent["id"]
    assert switch(c, eid, "manual", amt_lodging="999").status_code == 200

    stale = [
        {"amount_mode": "attachments", "base_mode": "attachments"},  # 新前端：自动模式下打开的页面
        {"amount_mode": "manual", "base_mode": "attachments"},  # 新前端：打开时是自动，刚关掉开关
        {"amount_mode": "attachments"},  # 旧前端（PR-N）：带的是打开时的模式
        {},  # 两个都不带：库里是手填，不拿空框覆盖
    ]
    for extra in stale:
        r = c.put(f"/api/entries/{eid}", json={**BASE, "description": "不该写进去", **extra})
        want = {"error": "mode_changed", "message": "这一笔刚在别处改过，请刷新后再改"}
        assert r.status_code == 409 and r.json() == want, extra
    js = detail(c, eid)
    assert (js["amount_mode"], js["amt_lodging"], js["total"], js["description"]) == ("manual", "999.00", "999.00", "")

    # base 对得上、没明确说 manual：四项不动，别的照改
    r = c.put(f"/api/entries/{eid}", json={**BASE, "base_mode": "manual", "description": "只改摘要"})
    assert r.status_code == 200, r.text
    assert (r.json()["total"], r.json()["description"]) == ("999.00", "只改摘要")
    # 旧前端在手填的页面上改：amount_mode=manual 就是 base，四项照写
    r = c.put(f"/api/entries/{eid}", json={**BASE, "amount_mode": "manual", "amt_office": "8"})
    assert r.status_code == 200 and r.json()["total"] == "8.00", r.text

    # 自动模式的那一笔：两个都不带的老请求照常改（四项本来就不看请求体）
    auto = new_entry(c)
    put_ok(c, auto["id"], img("b"), category="amt_office", amount="12")
    r = c.put(f"/api/entries/{auto['id']}", json={**BASE, "description": "老脚本", "amt_office": "1"})
    assert r.status_code == 200 and r.json()["total"] == "12.00", r.text


@pytest.mark.parametrize(
    "late_extra",
    [{"amount_mode": "attachments", "base_mode": "attachments"}, {"amount_mode": "attachments"}, {}],
    ids=["new-client", "old-client", "no-mode"],
)
def test_late_put_does_not_zero_manual_amounts(user_a, monkeypatch, late_extra):
    """PR #20 Codex 第 2 轮必须修 2（按 Codex 的复现）：一个在自动模式下打开的页面发的 PUT（不带金额），
    读到旧模式后、拿到行锁之前，另一个请求切成手填 999 并提交了。晚到的这个 409、什么都不写，999 留着。"""
    c = user_a.client
    ent = new_entry(c)
    put_ok(c, ent["id"], img("a"), category="amt_lodging", amount="100")
    real = ledger.clean_text
    in_clean, other_done = threading.Event(), threading.Event()

    def slow_clean(field, label, raw, *args, **kw):
        if field == "client" and raw == "晚到公司":
            in_clean.set()
            assert other_done.wait(10)
        return real(field, label, raw, *args, **kw)

    monkeypatch.setattr(ledger, "clean_text", slow_clean)
    out = {}

    def late():
        cl = new_client_for(user_a)
        # 不带金额：自动模式的页面四个框是空的
        body = {**BASE, "client": "晚到公司", "description": "晚到的", **late_extra}
        out["r"] = cl.put(f"/api/entries/{ent['id']}", json=body)

    t = threading.Thread(target=late)
    t.start()
    assert in_clean.wait(10)
    assert switch(c, ent["id"], "manual", base="attachments", amt_lodging="999").status_code == 200
    other_done.set()
    t.join(10)
    assert out["r"].status_code == 409 and out["r"].json()["error"] == "mode_changed", out["r"].text
    js = detail(c, ent["id"])
    got = (js["amount_mode"], js["amt_lodging"], js["total"], js["client"], js["description"])
    assert got == ("manual", "999.00", "999.00", "甲公司", "")
