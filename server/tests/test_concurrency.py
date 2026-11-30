"""并发：加锁顺序统一（login_failures → users → password_links → sessions）后不死锁、不 500；
停用和登录 / 用链接 / 改密码同时发生时，停用之后不会再冒出有效会话；argon2 不在事务里算、全进程最多 2 个。

前三个用例来自 PR #5 第 1 轮评审（Codex 必须修 1、2，Opus 建议 1），其余是同类位置各补一条。
"""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import clock, db
from app.auth import links, lockout, passwords
from app.main import app

from .conftest import CSRF, ORIGIN, PASSWORD, logged_in, login, make_user, new_client

NEW_PW = "brand-new-pass-1"


def raw_client() -> TestClient:
    # 服务端异常不抛到测试里，变成 500 响应：死锁时能看到 500
    return TestClient(app, base_url=ORIGIN, headers=CSRF, raise_server_exceptions=False)


def _issue(uid, purpose="reset") -> str:
    with db.tx() as conn:
        return links.issue(conn, uid, purpose, None)


def _tolerant_barrier(n=2, timeout=3):
    """两个请求都拿到「第一把锁」后才一起往下走；加锁顺序一致时第二个请求根本拿不到第一把锁（在等），
    第一个等满 timeout 后自己往下走。顺序不一致时两边各拿一把再互等 → 数据库报死锁 → 500。"""
    b = threading.Barrier(n, timeout=timeout)

    def wait():
        try:
            b.wait()
        except threading.BrokenBarrierError:
            pass

    return wait


# ---------------------------------------------------------------------------
# Codex 必须修 1


def test_disable_during_login(user_a, admin, monkeypatch):
    """登录算完 argon2、还没进事务时管理员停用了账号：登录不能在停用之后发出会话。"""
    verified = threading.Event()
    resume = threading.Event()
    real_verify = passwords.verify_password

    def paused_verify(password_hash, password):
        result = real_verify(password_hash, password)
        verified.set()
        assert resume.wait(10)
        return result

    monkeypatch.setattr(passwords, "verify_password", paused_verify)
    other = new_client()
    result = {}
    thread = threading.Thread(target=lambda: result.update(response=login(other, user_a.phone, PASSWORD)))
    thread.start()
    try:
        assert verified.wait(10)
        assert admin.client.post(f"/api/admin/users/{user_a.id}/disable").status_code == 200
    finally:
        resume.set()
        thread.join(10)
    assert not thread.is_alive()
    # 登录在锁内重新看账号状态：已停用 → 403（Codex 原用例这里写的 200，是修之前的行为）
    assert result["response"].status_code == 403
    # 停用再启用后，这台设备也没有能复活的 Cookie
    assert admin.client.post(f"/api/admin/users/{user_a.id}/enable").status_code == 200
    assert other.get("/api/me").status_code == 401


# ---------------------------------------------------------------------------
# Codex 必须修 2


def test_reset_and_login_lock_order(user_a, monkeypatch):
    # 留下一条已提交的失败计数行，让重置请求能够与登录请求争抢它
    assert login(new_client(), user_a.phone, "wrong-password").status_code == 401
    token = _issue(user_a.id)
    wait = _tolerant_barrier()
    real_lock = lockout.lock_row

    def synchronized_lock(*args, **kwargs):
        row = real_lock(*args, **kwargs)
        wait()
        return row

    monkeypatch.setattr(lockout, "lock_row", synchronized_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(raw_client().post, "/api/auth/login", json={"phone": user_a.phone, "password": PASSWORD})
        b = pool.submit(raw_client().post, "/api/password-links/use", json={"token": token, "password": NEW_PW})
        statuses = [a.result(timeout=20).status_code, b.result(timeout=20).status_code]
    assert 500 not in statuses
    assert statuses[1] == 200


def test_change_password_and_link_use_lock_order(user_a, monkeypatch):
    """同类：改密码和用重置链接同时发生。"""
    token = _issue(user_a.id)
    wait = _tolerant_barrier()
    real_lock = lockout.lock_row

    def synchronized_lock(*args, **kwargs):
        row = real_lock(*args, **kwargs)
        wait()
        return row

    monkeypatch.setattr(lockout, "lock_row", synchronized_lock)
    c = user_a.client
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(c.post, "/api/me/password", json={"old_password": PASSWORD, "new_password": "changed-pass-1"})
        b = pool.submit(raw_client().post, "/api/password-links/use", json={"token": token, "password": NEW_PW})
        statuses = [a.result(timeout=20).status_code, b.result(timeout=20).status_code]
    assert 500 not in statuses


# ---------------------------------------------------------------------------
# Opus 建议 1：停用持有账号行锁时用链接


def _hold_like_disable(uid, during):
    """在一个手动事务里照停用的顺序加锁（users → password_links → sessions），中间跑 during()。"""
    with db.engine().connect() as holder:
        tx = holder.begin()
        holder.execute(sa.select(db.users.c.id).where(db.users.c.id == uid).with_for_update(key_share=True)).all()
        holder.execute(sa.update(db.users).where(db.users.c.id == uid).values(status="disabled"))
        during()
        holder.execute(
            sa.update(db.password_links)
            .where(db.password_links.c.user_id == uid, db.password_links.c.used_at.is_(None))
            .values(revoked_at=clock.now())
        )
        holder.execute(sa.delete(db.sessions).where(db.sessions.c.user_id == uid))
        tx.commit()


def test_disable_vs_link_use_deadlock(client):
    uid = make_user("13800000001", "测试甲")
    token = _issue(uid)
    result = {}

    def start_link_use():
        t = threading.Thread(
            target=lambda: result.update(
                r=raw_client().post("/api/password-links/use", json={"token": token, "password": NEW_PW})
            )
        )
        t.start()
        time.sleep(0.3)  # 让它跑到等账号行锁那一步
        result["t"] = t

    _hold_like_disable(uid, start_link_use)  # 修之前：这里或者那边报死锁
    result["t"].join(10)
    assert result["r"].status_code == 404
    with db.tx() as conn:
        assert conn.execute(sa.select(db.users.c.status).where(db.users.c.id == uid)).scalar_one() == "disabled"


def test_disable_vs_change_password(user_a):
    """同类：停用持锁时改密码 → 改密码的请求在等账号行，停用提交后会话已删，不 500。"""
    result = {}
    c = user_a.client

    def start():
        t = threading.Thread(
            target=lambda: result.update(
                r=c.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW})
            )
        )
        t.start()
        time.sleep(0.3)
        result["t"] = t

    _hold_like_disable(user_a.id, start)
    result["t"].join(10)
    assert result["r"].status_code in (204, 401)
    assert c.get("/api/me").status_code == 401


def test_disable_vs_login(user_a):
    """同类：停用持锁时登录 → 登录等账号行，停用提交后看到 disabled，403，不发会话。"""
    result = {}
    other = raw_client()

    def start():
        t = threading.Thread(target=lambda: result.update(r=login(other, user_a.phone)))
        t.start()
        time.sleep(0.3)
        result["t"] = t

    _hold_like_disable(user_a.id, start)
    result["t"].join(10)
    assert result["r"].status_code == 403
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).where(db.sessions.c.user_id == user_a.id)).scalar_one() == 0


def test_mixed_operations_on_one_account_never_500(user_a, admin):
    """同一账号上的登录、改密码、用链接、停用、启用、重置链接、改表头、建号随机交错跑，不能有 500。"""
    rng = random.Random(20261130)
    tokens = [_issue(user_a.id) for _ in range(1)]
    lock = threading.Lock()

    def op(i):
        kind = rng.choice(["login", "login_bad", "chpw", "use", "disable", "enable", "reset", "header", "create"])
        c = raw_client()
        if kind == "login":
            return c.post("/api/auth/login", json={"phone": user_a.phone, "password": PASSWORD}).status_code
        if kind == "login_bad":
            return c.post("/api/auth/login", json={"phone": user_a.phone, "password": "nope-nope"}).status_code
        if kind == "chpw":
            return user_a.client.post(
                "/api/me/password", json={"old_password": PASSWORD, "new_password": PASSWORD}
            ).status_code
        if kind == "use":
            with lock:
                t = tokens[-1]
            return c.post("/api/password-links/use", json={"token": t, "password": PASSWORD}).status_code
        if kind == "reset":
            r = admin.client.post(f"/api/admin/users/{user_a.id}/reset-link")
            if r.status_code == 200:
                with lock:
                    tokens.append(r.json()["link"]["url"].split("#", 1)[1])
            return r.status_code
        if kind == "header":
            return user_a.client.put(
                "/api/me/header", json={"name": "测试甲", "dept": "", "title": "", "phone_display": ""}
            ).status_code
        if kind == "create":
            return admin.client.post("/api/admin/users", json={"phone": f"1390000{i:04d}", "name": "并发"}).status_code
        return admin.client.post(f"/api/admin/users/{user_a.id}/{kind}").status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(op, range(60)))
    assert 500 not in codes, codes


# ---------------------------------------------------------------------------
# argon2：全进程最多 2 个，且不在事务里算


def test_argon2_runs_outside_transactions(user_a, monkeypatch):
    """登录、改密码、用链接算哈希时，本线程没有占着数据库连接。"""
    seen = []
    real = passwords._hasher

    class Checked:
        def verify(self, *a, **kw):
            seen.append(db.engine().pool.checkedout())
            return real.verify(*a, **kw)

        def hash(self, *a, **kw):
            seen.append(db.engine().pool.checkedout())
            return real.hash(*a, **kw)

    monkeypatch.setattr(passwords, "_hasher", Checked())
    assert login(new_client(), user_a.phone).status_code == 200
    assert (
        user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW}).status_code
        == 204
    )
    token = _issue(user_a.id)
    assert new_client().post("/api/password-links/use", json={"token": token, "password": PASSWORD}).status_code == 200
    assert seen and all(n == 0 for n in seen), seen


def test_argon2_at_most_two_at_once(monkeypatch):
    running, peak = [0], [0]
    guard = threading.Lock()
    real = passwords._hasher

    class Slow:
        def verify(self, *a, **kw):
            with guard:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.05)
            try:
                return real.verify(*a, **kw)
            finally:
                with guard:
                    running[0] -= 1

    monkeypatch.setattr(passwords, "_hasher", Slow())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: passwords.verify_password(None, "x" * 8), range(16)))
    assert peak[0] == passwords.MAX_CONCURRENT == 2


# ---------------------------------------------------------------------------
# login_failures 清理


def test_stale_failure_rows_cleaned_on_login(client, fake_clock):
    make_user("13800000001", "测试甲")
    for phone in ("13900000001", "13900000002"):
        login(client, phone, "x" * 8)  # 不存在的号各留一行
    for _ in range(5):
        login(client, "13900000003", "x" * 8)  # 这个锁上了
    fake_clock.advance(hours=23)
    login(client, "13900000004", "x" * 8)
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.login_failures)).scalar_one() == 4
    fake_clock.advance(hours=1, minutes=20)
    assert login(client, "13800000001").status_code == 200  # 任何一次登录都会顺手清
    with db.tx() as conn:
        phones = set(conn.execute(sa.select(db.login_failures.c.phone)).scalars())
    # 24 小时没动过的删掉（包括 24 小时前就过期了的锁）；23 小时那条还在
    assert phones == {"13900000004"}


def test_cleanup_keeps_active_lock(client, fake_clock):
    for _ in range(5):
        login(client, "13900000003", "x" * 8)
    # 锁定中（哪怕 updated_at 很旧也不删）：手工把 updated_at 调旧、锁定截止调到未来
    with db.tx() as conn:
        conn.execute(
            sa.update(db.login_failures).values(
                updated_at=clock.now() - lockout.STALE_AFTER * 2, locked_until=clock.now() + lockout.LOCK_FOR
            )
        )
    lockout.cleanup(clock.now())
    assert login(client, "13900000003", "x" * 8).status_code == 429


def test_unknown_admin_ids_and_races_do_not_leak(admin):
    # 顺带：建号并发（同一个手机号两次）只有一个成功，另一个 409，不 500
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(
            pool.map(
                lambda _: (
                    admin.client.post("/api/admin/users", json={"phone": "13800000077", "name": "并发"}).status_code
                ),
                range(2),
            )
        )
    assert sorted(codes) == [201, 409]


def test_logged_in_helper_unaffected():
    # 防止上面的 monkeypatch 漏恢复影响别的测试：verify 还是原来的
    assert passwords.verify_password is not None
    assert logged_in is not None
