# 服务端测试

```bash
cd server
TEST_DATABASE_URL=postgresql+psycopg://<用户>:<口令>@127.0.0.1:<端口>/<测试库> uv run pytest -q
```

- 连真实 Postgres 16（REVIEW.md 12.6）。本机用临时 `initdb` 的库（SCRAM 认证）；**测试会清空这个库的 public schema**，别指到有数据的库。没设 `TEST_DATABASE_URL` 时用库的测试跳过，CI 上没设直接失败。
- 时间一律走 `app.clock`，测试里用 `fake_clock` 夹具（`fake_clock.advance(minutes=15)`），不 sleep。
- 测试数据的手机号、姓名都是虚构的（仓库公开）。

## 夹具（`conftest.py`）

| 夹具 | 是什么 |
| --- | --- |
| `client` | 未登录的 TestClient（https 源、默认带 `X-Requested-With: baoxiao`），库已清空 |
| `user_a` / `user_b` | 用户甲、乙：各自已登录的普通用户，`.id`、`.phone`、`.client` |
| `admin` | 已登录的管理员 |
| `fake_clock` | 可替换的时钟，起点 2026-11-30 10:00（上海） |
| `make_user(...)` / `login(...)` / `new_client()` | 直接往库里建账号、登录、开新客户端 |

## 隔离测试：每个带资源 id 的接口都要有「乙访问甲 → 404」

**以后每个带资源 id 的接口（行程、记账、附件、车补、结算存档、下载……）都要加一条用例：用户乙访问用户甲的资源返回 404**（REVIEW.md 12.3 第 3 条）。读、改、删、下载每个方法各一条。用 `assert_cross_user_404`：

```python
from .conftest import assert_cross_user_404


def test_trip_isolation(user_a, user_b):
    trip = user_a.client.post("/api/trips", json={...}).json()
    for method in ("GET", "PUT", "DELETE"):
        assert_cross_user_404(
            user_b.client, method, f"/api/trips/{trip['id']}", json={...} if method == "PUT" else None
        )
    # 甲自己照常能访问，且乙的操作没有改动甲的数据
    assert user_a.client.get(f"/api/trips/{trip['id']}").status_code == 200
```

是 404 不是 403：不能让乙知道这个 id 存在。

本 PR 里带资源 id 的接口只有成员管理那几个（`/api/admin/users/{id}/…`），它们不属于某个用户，所以示范的是：普通用户访问 → 403；不存在或不合法的 id → 404（`tests/test_admin_users.py`）。

数据库这一层也兜着：子表指向父表用 `(user_id, 父表 id)` 组合外键（`app/db.py`），乙的记账挂不到甲的行程上（`tests/test_migrations.py::test_cannot_attach_to_other_users_rows`）。
