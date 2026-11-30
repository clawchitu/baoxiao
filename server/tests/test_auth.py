"""登录、锁定、Cookie、滑动续期、退出、停用后旧会话失效。"""

import datetime as dt

import sqlalchemy as sa

from app import db
from app.auth import sessions
from app.auth.tokens import token_hash

from .conftest import PASSWORD, login, make_user, new_client

PHONE = "13800000001"


def _cookie_header(r) -> str:
    return next(v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("bx_session="))


def _session_rows():
    with db.tx() as conn:
        return conn.execute(sa.select(db.sessions)).all()


def test_login_success_sets_cookie(client):
    uid = make_user(PHONE, "测试甲", dept="测试部")
    r = login(client, PHONE)
    assert r.status_code == 200
    assert r.json()["id"] == str(uid)
    assert r.json()["name"] == "测试甲" and r.json()["dept"] == "测试部" and r.json()["is_admin"] is False
    c = _cookie_header(r)
    attrs = [a.strip().lower() for a in c.split(";")]
    assert "httponly" in attrs and "secure" in attrs and "samesite=lax" in attrs and "path=/" in attrs
    assert f"max-age={30 * 24 * 3600}" in attrs
    token = c.split(";")[0].split("=", 1)[1]
    assert len(token) >= 43  # 32 字节
    # 库里只存 sha256，不存明文
    rows = _session_rows()
    assert len(rows) == 1 and rows[0].token_hash == token_hash(token) and token not in rows[0].token_hash
    assert client.get("/api/me").json()["phone"] == PHONE
    with db.tx() as conn:
        assert conn.execute(sa.select(db.users.c.last_login_at)).scalar_one() is not None


def test_login_accepts_spaces_in_phone(client):
    make_user(PHONE, "测试甲")
    assert login(client, "138 0000 0001").status_code == 200


def test_login_failures_all_same_message(client):
    make_user(PHONE, "测试甲")
    make_user("13800000003", "没设密码", password=None)
    cases = [
        (PHONE, "wrong-password"),  # 密码错
        ("13900000000", PASSWORD),  # 手机号不存在
        ("13800000003", PASSWORD),  # 还没设密码
    ]
    bodies = set()
    for phone, pw in cases:
        r = login(client, phone, pw)
        assert r.status_code == 401
        bodies.add(r.text)
        assert "bx_session" not in r.headers.get("set-cookie", "")
    assert bodies == {'{"error":"bad_credentials","message":"手机号或密码不对"}'}


def test_login_bad_phone_format(client):
    r = login(client, "12345", PASSWORD)
    assert r.status_code == 422 and r.json()["fields"] == ["phone"]


def test_disabled_account(client):
    make_user(PHONE, "测试甲", status="disabled")
    # 密码错：和普通的错一样
    assert login(client, PHONE, "wrong-password").json()["error"] == "bad_credentials"
    # 密码对：才告诉是停用
    r = login(client, PHONE)
    assert r.status_code == 403 and r.json() == {"error": "disabled", "message": "账号已停用，请联系管理员"}
    assert not _session_rows()


def test_lockout_after_5_failures_and_unlock(client, fake_clock):
    make_user(PHONE, "测试甲")
    for _ in range(4):
        assert login(client, PHONE, "wrong-password").status_code == 401
    r = login(client, PHONE, "wrong-password")
    assert r.status_code == 429
    body = r.json()
    assert body["error"] == "locked" and body["message"] == "已锁定，10:15 后再试"
    assert body["locked_until"] == "2026-11-30T10:15:00+08:00"
    assert r.headers["retry-after"] == "900"
    # 锁定期间密码对也不行，也不延长锁定
    fake_clock.advance(minutes=14, seconds=59)
    r = login(client, PHONE)
    assert r.status_code == 429 and r.json()["locked_until"] == "2026-11-30T10:15:00+08:00"
    fake_clock.advance(seconds=1)
    assert login(client, PHONE).status_code == 200


def test_lock_expiry_resets_counter(client, fake_clock):
    make_user(PHONE, "测试甲")
    for _ in range(5):
        login(client, PHONE, "wrong-password")
    fake_clock.advance(minutes=15)
    # 解锁后从 0 重新计：再错 4 次还没锁，第 5 次锁
    for _ in range(4):
        assert login(client, PHONE, "wrong-password").status_code == 401
    assert login(client, PHONE, "wrong-password").status_code == 429


def test_success_clears_counter(client):
    make_user(PHONE, "测试甲")
    for _ in range(4):
        login(client, PHONE, "wrong-password")
    assert login(client, PHONE).status_code == 200
    for _ in range(4):
        assert login(client, PHONE, "wrong-password").status_code == 401
    with db.tx() as conn:
        assert conn.execute(sa.select(db.login_failures.c.failed_count)).scalar_one() == 4


def test_unknown_phone_is_locked_too(client):
    # 不存在的手机号也照样计、照样锁：响应和存在的账号一模一样
    for i in range(5):
        r = login(client, "13900000000", "x" * 8)
        assert r.status_code == (429 if i == 4 else 401)
    assert r.json()["message"] == "已锁定，10:15 后再试"


def test_lock_is_per_phone(client):
    make_user(PHONE, "测试甲")
    make_user("13800000002", "测试乙")
    for _ in range(5):
        login(client, PHONE, "wrong-password")
    assert login(client, "13800000002").status_code == 200


def test_logout(client):
    make_user(PHONE, "测试甲")
    login(client, PHONE)
    r = client.post("/api/auth/logout")
    assert r.status_code == 204
    c = _cookie_header(r).lower()
    assert "max-age=0" in c or "expires=" in c
    assert not _session_rows()
    assert client.get("/api/me").status_code == 401


def test_logout_without_session_is_ok(client):
    assert client.post("/api/auth/logout").status_code == 204


def test_me_requires_login(client):
    r = client.get("/api/me")
    assert r.status_code == 401 and r.json()["error"] == "unauthorized"
    client.cookies.set("bx_session", "not-a-real-token", domain="baoxiao.yuanhuishop.cn")
    assert client.get("/api/me").status_code == 401


def test_sliding_renewal_at_most_hourly(client, fake_clock):
    make_user(PHONE, "测试甲")
    login(client, PHONE)
    t0 = fake_clock.t
    (s0,) = _session_rows()
    assert s0.expires_at == t0 + dt.timedelta(days=30)
    # 不到一小时：不写库、不重发 Cookie
    fake_clock.advance(minutes=59)
    r = client.get("/api/me")
    assert r.status_code == 200 and "set-cookie" not in r.headers
    (s1,) = _session_rows()
    assert s1.expires_at == s0.expires_at and s1.last_seen_at == s0.last_seen_at
    # 满一小时：续到 now+30 天，Cookie 也重发
    fake_clock.advance(minutes=1)
    r = client.get("/api/me")
    assert r.status_code == 200
    assert f"max-age={30 * 24 * 3600}" in _cookie_header(r).lower()
    (s2,) = _session_rows()
    assert s2.expires_at == fake_clock.t + dt.timedelta(days=30)
    assert s2.last_seen_at == fake_clock.t


def test_session_kept_alive_by_use_and_expires_when_idle(client, fake_clock):
    make_user(PHONE, "测试甲")
    login(client, PHONE)
    # 每 20 天用一次：一直有效（超过最初的 30 天）
    for _ in range(3):
        fake_clock.advance(days=20)
        assert client.get("/api/me").status_code == 200
    # 30 天不用：过期，会话行也删掉
    fake_clock.advance(days=30)
    assert client.get("/api/me").status_code == 401
    assert not _session_rows()


def test_disabled_status_rejects_old_cookie_even_if_session_row_left(client):
    # 停用接口会删会话（test_admin_users 里测）；这里测兜底：会话行即使还在，非 active 也一律 401
    uid = make_user(PHONE, "测试甲")
    login(client, PHONE)
    with db.tx() as conn:
        conn.execute(sa.update(db.users).where(db.users.c.id == uid).values(status="disabled"))
    assert client.get("/api/me").status_code == 401
    assert not _session_rows()


def test_user_agent_stored_truncated(client):
    make_user(PHONE, "测试甲")
    client.post("/api/auth/login", json={"phone": PHONE, "password": PASSWORD}, headers={"User-Agent": "U" * 1000})
    (s,) = _session_rows()
    assert s.user_agent == "U" * sessions.USER_AGENT_MAX


def test_two_devices_have_separate_sessions(client):
    make_user(PHONE, "测试甲")
    other = new_client()
    login(client, PHONE)
    login(other, PHONE)
    assert len(_session_rows()) == 2
    client.post("/api/auth/logout")
    assert other.get("/api/me").status_code == 200


def test_concurrent_failures_counted_exactly(client):
    # 同一手机号并发输错：行锁串行，正好第 5 次锁上，之后的都是 429，计数不多不少
    from concurrent.futures import ThreadPoolExecutor

    make_user(PHONE, "测试甲")

    def attempt(_):
        return login(new_client(), PHONE, "wrong-password").status_code

    with ThreadPoolExecutor(max_workers=8) as ex:
        codes = list(ex.map(attempt, range(12)))
    assert codes.count(401) == 4 and codes.count(429) == 8
    with db.tx() as conn:
        row = conn.execute(sa.select(db.login_failures)).one()
    assert row.failed_count == 5 and row.locked_until is not None
