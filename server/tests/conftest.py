"""测试夹具：真实 Postgres（TEST_DATABASE_URL）、可替换的时钟、两个各自登录的用户甲乙、管理员。

用 DB 的测试只要用到下面的 `db_url` / `client` / `user_a` 等夹具，就会：
- 整个测试会话开始时把库清空、跑一遍迁移（alembic upgrade head）；
- 每个测试开始前清空所有表（迁移种进去的 settings 重新种回）。
本机没设 TEST_DATABASE_URL 时跳过；CI 上没设就失败（见 test_db.py）。
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import clock, db
from app.auth import passwords

ORIGIN = "https://baoxiao.yuanhuishop.cn"
CSRF = {"X-Requested-With": "baoxiao"}
# 测试里用的手机号、姓名都是虚构的（仓库公开，CLAUDE.md）
PASSWORD = "correct-horse-1"


@pytest.fixture(scope="session")
def db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI 上必须设 TEST_DATABASE_URL")
        pytest.skip("没设 TEST_DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    db.reset_engine()
    with db.engine().begin() as conn:
        # 下面要清空整个 public schema：库名里没有 test 字样就拒绝，TEST_DATABASE_URL 配错也清不到正式库
        name = conn.execute(sa.text("select current_database()")).scalar_one()
        if "test" not in name:
            pytest.exit(f"TEST_DATABASE_URL 指向的库 {name!r} 名字里没有 test，拒绝清空", returncode=2)
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    from alembic import command

    from app.cli import alembic_config

    command.upgrade(alembic_config(), "head")
    yield url
    db.reset_engine()


def truncate_all() -> None:
    names = ", ".join(t.name for t in db.metadata.sorted_tables)
    with db.tx() as conn:
        conn.execute(sa.text(f"TRUNCATE {names} CASCADE"))
        conn.execute(sa.insert(db.settings).values(key="car_rate_per_km", value="1.5"))


@pytest.fixture
def clean_db(db_url):
    truncate_all()
    yield


class FakeClock:
    def __init__(self, start: dt.datetime):
        self.t = start

    def __call__(self) -> dt.datetime:
        return self.t

    def advance(self, **kw) -> None:
        self.t += dt.timedelta(**kw)


@pytest.fixture
def fake_clock():
    c = FakeClock(dt.datetime(2026, 11, 30, 10, 0, tzinfo=clock.TZ))
    clock.set_now(c)
    yield c
    clock.set_now(None)


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch):
    monkeypatch.setenv("PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.delenv("ALLOW_DEV_ORIGINS", raising=False)


@pytest.fixture(autouse=True)
def files_dir(monkeypatch, tmp_path):
    """附件目录：每个测试一个空的临时目录（FILES_DIR）。"""
    d = tmp_path / "files"
    d.mkdir()
    monkeypatch.setenv("FILES_DIR", str(d))
    return d


def new_client() -> TestClient:
    from app.main import app

    # https：会话 Cookie 带 Secure，http 下 httpx 不会回传
    return TestClient(app, base_url=ORIGIN, headers=CSRF)


@pytest.fixture
def client(clean_db, fake_clock) -> TestClient:
    return new_client()


def make_user(
    phone: str,
    name: str,
    *,
    password: str | None = PASSWORD,
    is_admin: bool = False,
    status: str | None = None,
    dept: str = "",
) -> uuid.UUID:
    uid = uuid.uuid4()
    with db.tx() as conn:
        conn.execute(
            sa.insert(db.users).values(
                id=uid,
                phone=phone,
                name=name,
                dept=dept,
                is_admin=is_admin,
                password_hash=passwords.hash_password(password) if password else None,
                status=status or ("active" if password else "invited"),
                created_at=clock.now(),
            )
        )
    return uid


def login(c: TestClient, phone: str, password: str = PASSWORD):
    return c.post("/api/auth/login", json={"phone": phone, "password": password})


@dataclass
class LoggedIn:
    id: uuid.UUID
    phone: str
    client: TestClient


def logged_in(phone: str, name: str, **kw) -> LoggedIn:
    uid = make_user(phone, name, **kw)
    c = new_client()
    r = login(c, phone)
    assert r.status_code == 200, r.text
    return LoggedIn(uid, phone, c)


@pytest.fixture
def user_a(clean_db, fake_clock) -> LoggedIn:
    """用户甲（普通用户，已登录）。"""
    return logged_in("13800000001", "测试甲", dept="测试部")


@pytest.fixture
def user_b(clean_db, fake_clock) -> LoggedIn:
    """用户乙（普通用户，已登录）。"""
    return logged_in("13800000002", "测试乙", dept="测试部")


@pytest.fixture
def admin(clean_db, fake_clock) -> LoggedIn:
    """管理员（已登录）。"""
    return logged_in("13800000009", "测试管理员", is_admin=True)


def assert_cross_user_404(client_b: TestClient, method: str, url_of_a_resource: str, **kw) -> None:
    """用户乙访问用户甲的资源必须是 404（不是 403，也不能透露资源存在；REVIEW.md 12.3 第 3 条）。

    以后每个带资源 id 的接口都要加一条这样的用例，见 tests/README.md。
    """
    r = client_b.request(method, url_of_a_resource, **kw)
    assert r.status_code == 404, f"{method} {url_of_a_resource}：乙访问甲的资源应为 404，实际 {r.status_code} {r.text}"
