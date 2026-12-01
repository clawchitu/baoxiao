"""取消标记（迁移 0003，PR-M Codex 第 3 轮必须修）：逐笔确认点「不要」时，建记账的请求可能还在路上。
删除（不管这笔在不在）记下 (user_id, id)，之后用这个 id 建记账一律 409「已取消」，什么都不建，附件也挂不上。
同一个 id 的建和删用 advisory lock 排队，不会交错。"""

import threading
import time
import uuid

from app.routes import entries as entries_route

from .conftest import new_client
from .ledger_helpers import upload


def _body(entry_id: str, **kw) -> dict:
    return {"id": entry_id, "mode": "local", "client": "甲公司", "date": "2026-11-05", "amt_transport": "128.00", **kw}


def test_delete_before_create_blocks_create(user_a):
    """删除先到（这笔还不存在）：404；之后晚到的建记账 409「已取消」，不建，也传不了附件。"""
    c = user_a.client
    eid = str(uuid.uuid4())
    assert c.delete(f"/api/entries/{eid}").status_code == 404
    r = c.post("/api/entries", json=_body(eid))
    assert r.status_code == 409 and r.json()["error"] == "cancelled" and r.json()["message"] == "这一笔已取消"
    assert c.get(f"/api/entries/{eid}").status_code == 404
    assert upload(c, eid).status_code == 404
    assert c.delete(f"/api/entries/{eid}").status_code == 404  # 再删一次也照旧


def test_create_delete_then_retry_does_not_recreate(user_a):
    """建好、删掉之后，同一个 id 重试建记账：不会把删掉的那笔建回来。"""
    c = user_a.client
    eid = str(uuid.uuid4())
    assert c.post("/api/entries", json=_body(eid)).status_code == 201
    assert c.delete(f"/api/entries/{eid}").status_code == 204
    r = c.post("/api/entries", json=_body(eid))
    assert r.status_code == 409 and r.json()["error"] == "cancelled"
    assert c.get(f"/api/entries/{eid}").status_code == 404


def test_idempotent_retry_still_returns_existing(user_a):
    """正常的重试（同一个 id、那笔已经建好）照旧返回已有那笔。"""
    c = user_a.client
    eid = str(uuid.uuid4())
    first = c.post("/api/entries", json=_body(eid))
    again = c.post("/api/entries", json=_body(eid))
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == eid and again.json()["amt_transport"] == "128.00"


def test_tombstones_are_per_user(user_a, user_b):
    """别人删过（记了取消标记）的 id 不挡自己；自己的取消标记也只挡自己。"""
    eid = str(uuid.uuid4())
    assert user_a.client.delete(f"/api/entries/{eid}").status_code == 404
    assert user_b.client.post("/api/entries", json=_body(eid)).status_code == 201
    assert user_a.client.post("/api/entries", json=_body(eid)).status_code == 409
    # 乙删甲的记账：404，不动甲的那笔；乙自己的取消标记不挡甲
    other = str(uuid.uuid4())
    assert user_a.client.post("/api/entries", json=_body(other)).status_code == 201
    assert user_b.client.delete(f"/api/entries/{other}").status_code == 404
    assert user_a.client.get(f"/api/entries/{other}").status_code == 200
    assert user_a.client.post("/api/entries", json=_body(other)).status_code == 200


def test_delete_waits_for_inflight_create(user_a, monkeypatch):
    """建记账已经进了服务端、还没提交时删除到了：删除排在它后面，等它提交后把它删掉，最后没有这笔，重试也建不回来。"""
    c = user_a.client
    eid = str(uuid.uuid4())
    entered = threading.Event()
    real_clean = entries_route._clean

    def slow_clean(*args, **kw):
        entered.set()
        time.sleep(0.5)  # 拿着锁、还没插入 / 提交
        return real_clean(*args, **kw)

    monkeypatch.setattr(entries_route, "_clean", slow_clean)
    results: dict[str, int] = {}
    c2 = new_client()  # 另一个连接、同一个会话：两个请求真并发
    c2.cookies.update(c.cookies)
    t = threading.Thread(
        target=lambda: results.__setitem__("post", c2.post("/api/entries", json=_body(eid)).status_code)
    )
    t.start()
    assert entered.wait(5)
    results["delete"] = c.delete(f"/api/entries/{eid}").status_code
    t.join(10)
    assert results == {"post": 201, "delete": 204}
    assert c.get(f"/api/entries/{eid}").status_code == 404
    assert c.post("/api/entries", json=_body(eid)).status_code == 409
