"""写操作防跨站：自定义请求头 + Origin（REVIEW.md 12.3 第 4 条）。登录、退出也算写操作。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app

from .conftest import ORIGIN, PASSWORD, make_user

WRITES = [
    ("POST", "/api/auth/login", {"phone": "13800000001", "password": PASSWORD}),
    ("POST", "/api/auth/logout", None),
    ("PUT", "/api/me/header", {"name": "x", "dept": "", "title": "", "phone_display": ""}),
    ("POST", "/api/me/password", {"old_password": PASSWORD, "new_password": "new-password-1"}),
    ("POST", "/api/password-links/check", {"token": "sometoken"}),
    ("POST", "/api/password-links/use", {"token": "sometoken", "password": "new-password-1"}),
    ("POST", "/api/admin/users", {"phone": "13800000005", "name": "x"}),
    ("POST", "/api/admin/users/00000000-0000-0000-0000-000000000000/disable", None),
    ("DELETE", "/api/nope", None),
]


@pytest.fixture
def raw(clean_db, fake_clock):
    make_user("13800000001", "测试甲")
    return TestClient(app, base_url=ORIGIN)


@pytest.mark.parametrize("method,url,body", WRITES)
def test_write_without_header_is_403(raw, method, url, body):
    r = raw.request(method, url, json=body)
    assert r.status_code == 403 and r.json()["error"] == "csrf"
    # 拦下的响应照样带安全响应头
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


@pytest.mark.parametrize("method,url,body", WRITES)
def test_write_with_wrong_header_value_is_403(raw, method, url, body):
    assert raw.request(method, url, json=body, headers={"X-Requested-With": "XMLHttpRequest"}).status_code == 403


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "null", "http://baoxiao.yuanhuishop.cn", "http://localhost:5173"]
)
def test_wrong_origin_is_403(raw, origin):
    r = raw.post(
        "/api/auth/login",
        json={"phone": "13800000001", "password": PASSWORD},
        headers={"X-Requested-With": "baoxiao", "Origin": origin},
    )
    assert r.status_code == 403


def test_right_origin_or_no_origin_passes(raw):
    for h in ({"Origin": ORIGIN}, {}):
        r = raw.post(
            "/api/auth/login",
            json={"phone": "13800000001", "password": PASSWORD},
            headers={"X-Requested-With": "baoxiao", **h},
        )
        assert r.status_code == 200


def test_dev_origins_only_when_enabled(raw, monkeypatch):
    def go(origin):
        return raw.post(
            "/api/auth/login",
            json={"phone": "13800000001", "password": PASSWORD},
            headers={"X-Requested-With": "baoxiao", "Origin": origin},
        ).status_code

    assert go("http://localhost:5173") == 403
    monkeypatch.setenv("ALLOW_DEV_ORIGINS", "1")
    assert go("http://localhost:5173") == 200
    assert go("http://127.0.0.1:5173") == 200
    assert go("http://localhost:3000") == 403


def test_reads_do_not_need_header(raw):
    assert raw.get("/api/me").status_code == 401  # 未登录，但没被防跨站拦
    assert raw.get("/healthz").status_code == 200


def test_non_api_paths_not_checked(raw):
    assert raw.post("/healthz").status_code == 405
