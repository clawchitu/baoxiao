"""一次性设置密码链接：建号和重置共用；一次性、7 天过期、新链接作废旧的、设完直接登录。"""

import sqlalchemy as sa

from app import db
from app.auth import links
from app.auth.tokens import token_hash

from .conftest import PASSWORD, login, make_user, new_client

PHONE = "13800000001"
NEW_PW = "brand-new-pass-1"


def _issue(uid, purpose="setup") -> str:
    with db.tx() as conn:
        return links.issue(conn, uid, purpose, None)


def test_get_valid_link(client):
    uid = make_user(PHONE, "测试甲", password=None, dept="测试部")
    token = _issue(uid)
    r = client.post("/api/password-links/check", json={"token": token})
    assert r.status_code == 200
    assert r.json() == {"phone": PHONE, "purpose": "setup", "name": "测试甲", "dept": "测试部"}
    # 库里只存 sha256
    with db.tx() as conn:
        (h,) = conn.execute(sa.select(db.password_links.c.token_hash)).one()
    assert h == token_hash(token)


def test_unknown_or_overlong_token_404(client):
    assert client.post("/api/password-links/check", json={"token": "nope"}).status_code == 404
    assert client.post("/api/password-links/check", json={"token": "a" * 500}).status_code == 422
    assert client.post("/api/password-links/check", json={"token": ""}).status_code == 404
    r = client.post("/api/password-links/use", json={"token": "nope", "password": NEW_PW})
    assert r.status_code == 404 and r.json()["message"] == "链接已失效，请联系管理员重新发"


def test_setup_sets_password_activates_and_logs_in(client):
    uid = make_user(PHONE, "测试甲", password=None)
    token = _issue(uid)
    r = client.post(
        "/api/password-links/use", json={"token": token, "password": NEW_PW, "name": " 改名甲 ", "dept": " 测试部 "}
    )
    assert r.status_code == 200
    assert r.json()["name"] == "改名甲" and r.json()["dept"] == "测试部"
    assert "bx_session=" in r.headers["set-cookie"]
    assert client.get("/api/me").status_code == 200
    with db.tx() as conn:
        u = conn.execute(sa.select(db.users).where(db.users.c.id == uid)).one()
    assert u.status == "active" and u.last_login_at is not None
    # 新密码能登录
    assert login(new_client(), PHONE, NEW_PW).status_code == 200


def test_setup_blank_name_keeps_existing(client):
    uid = make_user(PHONE, "测试甲", password=None, dept="测试部")
    token = _issue(uid)
    r = client.post("/api/password-links/use", json={"token": token, "password": NEW_PW, "name": "  ", "dept": None})
    assert r.json()["name"] == "测试甲" and r.json()["dept"] == "测试部"


def test_reset_ignores_name_and_kills_other_sessions(client):
    uid = make_user(PHONE, "测试甲")
    other = new_client()
    assert login(other, PHONE).status_code == 200
    token = _issue(uid, "reset")
    r = client.post("/api/password-links/use", json={"token": token, "password": NEW_PW, "name": "别的名字"})
    assert r.status_code == 200 and r.json()["name"] == "测试甲"
    assert other.get("/api/me").status_code == 401  # 旧会话失效
    assert client.get("/api/me").status_code == 200  # 新会话有效
    assert login(new_client(), PHONE, PASSWORD).status_code == 401  # 旧密码不行了


def test_link_is_single_use(client):
    uid = make_user(PHONE, "测试甲", password=None)
    token = _issue(uid)
    assert client.post("/api/password-links/use", json={"token": token, "password": NEW_PW}).status_code == 200
    assert client.post("/api/password-links/check", json={"token": token}).status_code == 404
    assert (
        client.post("/api/password-links/use", json={"token": token, "password": "another-pass-1"}).status_code == 404
    )


def test_link_expires_after_7_days(client, fake_clock):
    uid = make_user(PHONE, "测试甲", password=None)
    token = _issue(uid)
    fake_clock.advance(days=6, hours=23, minutes=59)
    assert client.post("/api/password-links/check", json={"token": token}).status_code == 200
    fake_clock.advance(minutes=1)
    assert client.post("/api/password-links/check", json={"token": token}).status_code == 404
    assert client.post("/api/password-links/use", json={"token": token, "password": NEW_PW}).status_code == 404


def test_new_link_revokes_unused_old_ones(client):
    uid = make_user(PHONE, "测试甲", password=None)
    old = _issue(uid)
    new = _issue(uid)
    assert client.post("/api/password-links/check", json={"token": old}).status_code == 404
    assert client.post("/api/password-links/check", json={"token": new}).status_code == 200


def test_new_link_for_other_user_does_not_revoke(client):
    a = make_user(PHONE, "测试甲", password=None)
    b = make_user("13800000002", "测试乙", password=None)
    ta = _issue(a)
    _issue(b)
    assert client.post("/api/password-links/check", json={"token": ta}).status_code == 200


def test_disabled_user_link_is_404(client):
    uid = make_user(PHONE, "测试甲", status="disabled")
    token = _issue(uid, "reset")
    assert client.post("/api/password-links/check", json={"token": token}).status_code == 404
    assert client.post("/api/password-links/use", json={"token": token, "password": NEW_PW}).status_code == 404
    with db.tx() as conn:
        assert conn.execute(sa.select(db.users.c.status)).scalar_one() == "disabled"


def test_password_policy(client):
    uid = make_user(PHONE, "测试甲", password=None)
    token = _issue(uid)
    r = client.post("/api/password-links/use", json={"token": token, "password": "short"})
    assert r.status_code == 422 and r.json()["message"] == "密码至少 8 位"
    assert client.post("/api/password-links/use", json={"token": token, "password": "x" * 129}).status_code == 422
    # 不合规不消耗链接
    assert client.post("/api/password-links/check", json={"token": token}).status_code == 200


def test_setup_clears_login_lock(client):
    uid = make_user(PHONE, "测试甲")
    for _ in range(5):
        login(client, PHONE, "wrong-password")
    assert login(client, PHONE).status_code == 429
    token = _issue(uid, "reset")
    assert client.post("/api/password-links/use", json={"token": token, "password": NEW_PW}).status_code == 200
    assert login(new_client(), PHONE, NEW_PW).status_code == 200


def test_validation_error_does_not_echo_password(client):
    uid = make_user(PHONE, "测试甲", password=None)
    token = _issue(uid)
    secret = "s3cret-" + "x" * 200
    r = client.post("/api/password-links/use", json={"token": token, "password": secret})
    assert r.status_code == 422 and secret not in r.text
