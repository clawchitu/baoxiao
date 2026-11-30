"""个人表头读写、改密码。"""

from .conftest import PASSWORD, login, new_client

NEW_PW = "brand-new-pass-1"


def test_me_has_header_and_admin_flag(user_a):
    r = user_a.client.get("/api/me")
    assert r.status_code == 200
    assert set(r.json()) == {"id", "phone", "is_admin", "name", "dept", "title", "phone_display"}
    assert r.json()["is_admin"] is False


def test_put_header_trims_and_persists(user_a):
    body = {"name": " 测试甲 ", "dept": "测试部\t", "title": " 工程师", "phone_display": " 0510-0000000 "}
    r = user_a.client.put("/api/me/header", json=body)
    assert r.status_code == 200
    expect = {"name": "测试甲", "dept": "测试部", "title": "工程师", "phone_display": "0510-0000000"}
    assert {k: r.json()[k] for k in expect} == expect
    me = user_a.client.get("/api/me").json()
    assert {k: me[k] for k in expect} == expect


def test_put_header_allows_empty_and_limits_length(user_a):
    ok = {"name": "", "dept": "", "title": "", "phone_display": ""}
    assert user_a.client.put("/api/me/header", json=ok).status_code == 200
    r = user_a.client.put("/api/me/header", json={**ok, "name": "名" * 21})
    assert r.status_code == 422 and r.json()["fields"] == ["name"] and "姓名最多 20 个字" == r.json()["message"]
    assert user_a.client.put("/api/me/header", json={**ok, "name": " " + "名" * 20 + " "}).status_code == 200
    assert user_a.client.put("/api/me/header", json={**ok, "dept": "x" * 201}).status_code == 422
    assert user_a.client.put("/api/me/header", json={"name": "x"}).status_code == 422


def test_header_only_changes_own_row(user_a, user_b):
    user_a.client.put("/api/me/header", json={"name": "改过的甲", "dept": "", "title": "", "phone_display": ""})
    assert user_b.client.get("/api/me").json()["name"] == "测试乙"


def test_change_password_keeps_current_kills_others(user_a):
    other = new_client()
    assert login(other, user_a.phone).status_code == 200
    r = user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW})
    assert r.status_code == 204
    assert user_a.client.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401
    assert login(new_client(), user_a.phone, PASSWORD).status_code == 401
    assert login(new_client(), user_a.phone, NEW_PW).status_code == 200


def test_change_password_wrong_old(user_a):
    r = user_a.client.post("/api/me/password", json={"old_password": "wrong-one", "new_password": NEW_PW})
    assert r.status_code == 400 and r.json()["error"] == "wrong_password"
    assert login(new_client(), user_a.phone, PASSWORD).status_code == 200


def test_change_password_policy(user_a):
    r = user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": "1234567"})
    assert r.status_code == 422 and r.json()["message"] == "密码至少 8 位"


def test_me_endpoints_require_login(client):
    assert client.get("/api/me").status_code == 401
    assert (
        client.put("/api/me/header", json={"name": "", "dept": "", "title": "", "phone_display": ""}).status_code == 401
    )
    assert client.post("/api/me/password", json={"old_password": "a", "new_password": NEW_PW}).status_code == 401


def test_wrong_old_password_counts_toward_lockout(user_a):
    for _ in range(4):
        r = user_a.client.post("/api/me/password", json={"old_password": "wrong-one", "new_password": NEW_PW})
        assert r.status_code == 400
    r = user_a.client.post("/api/me/password", json={"old_password": "wrong-one", "new_password": NEW_PW})
    assert r.status_code == 429 and r.json()["error"] == "locked"
    # 锁定期间原密码对也改不了，登录也锁着
    r = user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW})
    assert r.status_code == 429
    assert login(new_client(), user_a.phone).status_code == 429


def test_change_password_success_clears_counter(user_a, fake_clock):
    for _ in range(3):
        user_a.client.post("/api/me/password", json={"old_password": "wrong-one", "new_password": NEW_PW})
    assert (
        user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW}).status_code
        == 204
    )
    for _ in range(4):
        assert login(new_client(), user_a.phone, "wrong-password").status_code == 401


def test_change_password_revokes_unused_links(user_a):
    from app import db
    from app.auth import links

    with db.tx() as conn:
        token = links.issue(conn, user_a.id, "reset", None)
    assert (
        user_a.client.post("/api/me/password", json={"old_password": PASSWORD, "new_password": NEW_PW}).status_code
        == 204
    )
    assert new_client().post("/api/password-links/check", json={"token": token}).status_code == 404
