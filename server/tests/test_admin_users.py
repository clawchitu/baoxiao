"""成员管理：仅管理员；只返回账号信息；建号出链接；停用立刻失效；启用；重置；不能停用自己和最后一个管理员。

也是隔离脚手架的示范（tests/README.md）：带资源 id 的接口，普通用户 403，不存在的 id 404。
"""

import uuid

import pytest
import sqlalchemy as sa

from app import db
from app.auth import links

from .conftest import PASSWORD, assert_cross_user_404, logged_in, login, make_user, new_client

ID_ACTIONS = ("disable", "enable", "reset-link")


def _token(url: str) -> str:
    assert url.startswith("https://baoxiao.yuanhuishop.cn/set-password#")
    return url.split("#", 1)[1]


def test_normal_user_gets_403_everywhere(user_a, user_b):
    c = user_a.client
    assert c.get("/api/admin/users").status_code == 403
    assert c.post("/api/admin/users", json={"phone": "13800000005", "name": "x"}).status_code == 403
    for action in ID_ACTIONS:
        r = c.post(f"/api/admin/users/{user_b.id}/{action}")
        assert r.status_code == 403 and r.json()["error"] == "forbidden"
    with db.tx() as conn:
        assert conn.execute(sa.select(db.users.c.status).where(db.users.c.id == user_b.id)).scalar_one() == "active"


def test_anonymous_gets_401(client):
    assert client.get("/api/admin/users").status_code == 401


@pytest.mark.parametrize("action", ID_ACTIONS)
def test_unknown_or_malformed_id_404(admin, action):
    assert_cross_user_404(admin.client, "POST", f"/api/admin/users/{uuid.uuid4()}/{action}")
    assert_cross_user_404(admin.client, "POST", f"/api/admin/users/not-a-uuid/{action}")


def test_assert_cross_user_404_catches_leaks(admin, user_b):
    # 脚手架自检：返回 200 时必须报错
    with pytest.raises(AssertionError, match="应为 404"):
        assert_cross_user_404(admin.client, "POST", f"/api/admin/users/{user_b.id}/enable")


def test_list_has_account_info_only(admin, user_a):
    r = admin.client.get("/api/admin/users")
    assert r.status_code == 200
    users = r.json()["users"]
    assert sorted(u["phone"] for u in users) == ["13800000001", "13800000009"]
    assert set(users[0]) == {
        "id",
        "phone",
        "name",
        "dept",
        "status",
        "is_admin",
        "has_password",
        "created_at",
        "last_login_at",
    }
    assert "password_hash" not in r.text


def test_create_user_returns_link_that_works(admin):
    r = admin.client.post("/api/admin/users", json={"phone": "138 0000 0005", "name": " 新成员 "})
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["phone"] == "13800000005" and body["user"]["name"] == "新成员"
    assert body["user"]["status"] == "invited" and body["user"]["is_admin"] is False
    assert body["link"]["purpose"] == "setup" and body["link"]["expires_in_days"] == 7
    token = _token(body["link"]["url"])
    c = new_client()
    assert c.post("/api/password-links/check", json={"token": token}).json()["name"] == "新成员"
    assert (
        c.post(
            "/api/password-links/use", json={"token": token, "password": "member-pass-1", "dept": "测试部"}
        ).status_code
        == 200
    )
    assert c.get("/api/me").json()["dept"] == "测试部"
    with db.tx() as conn:
        assert conn.execute(sa.select(db.password_links.c.created_by)).scalar_one() == admin.id


def test_create_admin_user(admin):
    r = admin.client.post("/api/admin/users", json={"phone": "13800000006", "name": "第二管理员", "is_admin": True})
    assert r.json()["user"]["is_admin"] is True


def test_create_user_validation(admin):
    assert admin.client.post("/api/admin/users", json={"phone": "123", "name": "x"}).status_code == 422
    assert admin.client.post("/api/admin/users", json={"phone": "13800000005", "name": "  "}).status_code == 422
    r = admin.client.post("/api/admin/users", json={"phone": admin.phone, "name": "重复"})
    assert r.status_code == 409 and r.json()["error"] == "phone_taken"


def test_disable_kills_sessions_immediately(admin, user_a):
    assert user_a.client.get("/api/me").status_code == 200
    r = admin.client.post(f"/api/admin/users/{user_a.id}/disable")
    assert r.status_code == 200 and r.json()["user"]["status"] == "disabled"
    assert user_a.client.get("/api/me").status_code == 401
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).where(db.sessions.c.user_id == user_a.id)).scalar_one() == 0
    # 输对密码也进不来，提示停用
    assert login(new_client(), user_a.phone).json()["error"] == "disabled"


def test_disable_revokes_pending_links(admin):
    r = admin.client.post("/api/admin/users", json={"phone": "13800000005", "name": "新成员"})
    token = _token(r.json()["link"]["url"])
    admin.client.post(f"/api/admin/users/{r.json()['user']['id']}/disable")
    admin.client.post(f"/api/admin/users/{r.json()['user']['id']}/enable")
    # 启用后旧链接也不复活
    assert new_client().post("/api/password-links/check", json={"token": token}).status_code == 404


def test_enable_restores_status(admin, user_a):
    admin.client.post(f"/api/admin/users/{user_a.id}/disable")
    r = admin.client.post(f"/api/admin/users/{user_a.id}/enable")
    assert r.json()["user"]["status"] == "active"
    assert login(new_client(), user_a.phone).status_code == 200
    # 没设过密码的启用后回到 invited
    uid = make_user("13800000007", "没设密码", password=None, status="disabled")
    assert admin.client.post(f"/api/admin/users/{uid}/enable").json()["user"]["status"] == "invited"


def test_reset_link(admin, user_a):
    r = admin.client.post(f"/api/admin/users/{user_a.id}/reset-link")
    assert r.status_code == 200 and r.json()["link"]["purpose"] == "reset"
    token = _token(r.json()["link"]["url"])
    # 出新链接不影响现有会话，用了链接才踢掉
    assert user_a.client.get("/api/me").status_code == 200
    r2 = admin.client.post(f"/api/admin/users/{user_a.id}/reset-link")
    assert new_client().post("/api/password-links/check", json={"token": token}).status_code == 404  # 旧的作废
    c = new_client()
    assert (
        c.post(
            "/api/password-links/use", json={"token": _token(r2.json()["link"]["url"]), "password": "reset-pass-1"}
        ).status_code
        == 200
    )
    assert user_a.client.get("/api/me").status_code == 401
    assert login(new_client(), user_a.phone, PASSWORD).status_code == 401


def test_reset_link_for_invited_user_is_setup(admin):
    uid = make_user("13800000007", "没设密码", password=None)
    assert admin.client.post(f"/api/admin/users/{uid}/reset-link").json()["link"]["purpose"] == "setup"


def test_reset_link_for_disabled_user_refused(admin, user_a):
    admin.client.post(f"/api/admin/users/{user_a.id}/disable")
    r = admin.client.post(f"/api/admin/users/{user_a.id}/reset-link")
    assert r.status_code == 400 and r.json()["error"] == "disabled"
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(links.pl)).scalar_one() == 0


def test_cannot_disable_self(admin):
    r = admin.client.post(f"/api/admin/users/{admin.id}/disable")
    assert r.status_code == 400 and r.json()["error"] == "cannot_disable_self"
    assert admin.client.get("/api/me").status_code == 200


def test_admins_can_disable_each_other_but_not_all(admin):
    second = logged_in("13800000008", "第二管理员", is_admin=True)
    assert second.client.post(f"/api/admin/users/{admin.id}/disable").status_code == 200
    # admin 已停用，会话没了，停不了 second
    assert admin.client.post(f"/api/admin/users/{second.id}/disable").status_code == 401
    assert second.client.get("/api/me").status_code == 200


def test_last_admin_guard_when_requests_race(admin):
    """两个管理员同时互相停用：后提交的那个请求鉴权时自己还是 active（请求在对方提交前已过鉴权），
    事务里加锁重数时发现除了目标已经没有 active 管理员 → 拒绝，不会把管理员停光。
    用 dependency_overrides 固定「已过鉴权」的那一刻，不靠线程时序。"""
    from app.auth.sessions import CurrentUser, require_admin
    from app.main import app

    second = logged_in("13800000008", "第二管理员", is_admin=True)
    # second 的请求已过鉴权（这时它还是 active）
    stale = CurrentUser(
        id=second.id,
        session_id=uuid.uuid4(),
        phone=second.phone,
        is_admin=True,
        name="",
        dept="",
        title="",
        phone_display="",
    )
    # admin 先提交了「停用 second」
    assert admin.client.post(f"/api/admin/users/{second.id}/disable").status_code == 200
    app.dependency_overrides[require_admin] = lambda: stale
    try:
        r = second.client.post(f"/api/admin/users/{admin.id}/disable")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 400 and r.json()["error"] == "last_admin"
    with db.tx() as conn:
        assert conn.execute(sa.select(db.users.c.status).where(db.users.c.id == admin.id)).scalar_one() == "active"


def test_disabling_normal_user_not_blocked_by_admin_guard(admin, user_a):
    # 只有一个管理员时，停用普通用户照常
    assert admin.client.post(f"/api/admin/users/{user_a.id}/disable").status_code == 200
