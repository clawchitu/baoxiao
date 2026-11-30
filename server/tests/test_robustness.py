"""可预见的怪输入不 500；冷启动并发只建一个连接池。"""

import threading
import time

import sqlalchemy as sa

from app import db
from app.auth import links

from .conftest import PASSWORD, login, make_user, new_client

NUL = "a\x00b"


def test_nul_in_any_text_field_is_422_not_500(user_a, admin):
    c = user_a.client
    hdr = {"name": "", "dept": "", "title": "", "phone_display": ""}
    for k in hdr:
        r = c.put("/api/me/header", json={**hdr, k: NUL})
        assert r.status_code == 422, k
    assert c.post("/api/me/password", json={"old_password": NUL, "new_password": "brand-new-pass-1"}).status_code == 422
    assert login(new_client(), user_a.phone, NUL).status_code == 422
    assert login(new_client(), NUL, PASSWORD).status_code == 422
    assert admin.client.post("/api/admin/users", json={"phone": "13800000005", "name": NUL}).status_code == 422
    uid = make_user("13800000006", "没设密码", password=None)
    with db.tx() as conn:
        token = links.issue(conn, uid, "setup", None)
    r = new_client().post("/api/password-links/use", json={"token": token, "password": "brand-new-pass-1", "dept": NUL})
    assert r.status_code == 422
    assert new_client().post("/api/password-links/check", json={"token": token}).status_code == 200  # 没消耗链接


def test_cold_start_concurrent_requests_build_one_pool(db_url, monkeypatch):
    # 冷启动时多个线程同时第一次取 engine：只能建一个连接池，否则连接总数会超过 5
    calls = []
    real = sa.create_engine

    def slow_create_engine(*a, **kw):
        calls.append(1)
        time.sleep(0.05)  # 放大竞态窗口
        return real(*a, **kw)

    db.reset_engine()
    monkeypatch.setattr(db.sa, "create_engine", slow_create_engine)
    barrier = threading.Barrier(8)
    got = []

    def worker():
        barrier.wait()
        got.append(db.engine())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert len({id(e) for e in got}) == 1
    pool = got[0].pool
    assert pool.size() + pool._max_overflow <= 5
    db.reset_engine()


def test_disable_and_link_use_race(client):
    """停用和用设置密码链接同时发生：停用先提交时，设置密码那边必须查不到链接（404），
    不能把已停用的账号又设成 active。用一个手动事务先锁住账号行模拟「停用进行中」。"""
    uid = make_user("13800000001", "测试甲", password=None)
    with db.tx() as conn:
        token = links.issue(conn, uid, "setup", None)
    result = {}

    with db.engine().connect() as holder:
        tx = holder.begin()
        holder.execute(sa.update(db.users).where(db.users.c.id == uid).values(status="disabled"))

        def use_link():
            result["r"] = new_client().post(
                "/api/password-links/use", json={"token": token, "password": "brand-new-pass-1"}
            )

        t = threading.Thread(target=use_link)
        t.start()
        time.sleep(0.3)
        assert t.is_alive(), "设置密码请求应该在等账号行锁"
        tx.commit()
        t.join(timeout=10)
    assert result["r"].status_code == 404
    with db.tx() as conn:
        row = conn.execute(sa.select(db.users.c.status, db.users.c.password_hash).where(db.users.c.id == uid)).one()
    assert row.status == "disabled" and row.password_hash is None
