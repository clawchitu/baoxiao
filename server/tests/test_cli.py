import uuid

import sqlalchemy as sa

from app import cli, db

from .conftest import new_client


def test_usage():
    assert cli.main([]) == 2
    assert cli.main(["nope"]) == 2
    assert cli.main(["create-admin", "--phone", "13800000009"]) == 2  # 缺 --name


def _link(out: str) -> str:
    line = out.strip().splitlines()[-1]
    assert line.startswith("https://baoxiao.yuanhuishop.cn/set-password#")
    return line.split("#", 1)[1]


def test_create_admin_prints_link(clean_db, fake_clock, capsys):
    assert cli.main(["create-admin", "--phone", "13800000009", "--name", "测试管理员"]) == 0
    token = _link(capsys.readouterr().out)
    with db.tx() as conn:
        u = conn.execute(sa.select(db.users)).one()
    assert (u.phone, u.name, u.is_admin, u.status, u.password_hash) == (
        "13800000009",
        "测试管理员",
        True,
        "invited",
        None,
    )
    c = new_client()
    assert c.post("/api/password-links/check", json={"token": token}).json()["purpose"] == "setup"
    assert c.post("/api/password-links/use", json={"token": token, "password": "admin-pass-1"}).status_code == 200
    assert c.get("/api/me").json()["is_admin"] is True
    assert c.get("/api/admin/users").status_code == 200


def test_create_admin_existing_fails(clean_db, fake_clock, capsys):
    assert cli.main(["create-admin", "--phone", "13800000009", "--name", "测试管理员"]) == 0
    capsys.readouterr()
    assert cli.main(["create-admin", "--phone", "13800000009", "--name", "又一个"]) == 1
    assert "已经有账号" in capsys.readouterr().err
    with db.tx() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(db.users)).scalar_one() == 1


def test_create_admin_bad_input(clean_db, fake_clock):
    assert cli.main(["create-admin", "--phone", "123", "--name", "x"]) == 1
    assert cli.main(["create-admin", "--phone", "13800000009", "--name", "  "]) == 1


def test_reset_link(clean_db, fake_clock, capsys):
    assert cli.main(["reset-link", "--phone", "13800000009"]) == 1
    cli.main(["create-admin", "--phone", "13800000009", "--name", "测试管理员"])
    first = _link(capsys.readouterr().out)
    assert cli.main(["reset-link", "--phone", "13800000009"]) == 0
    second = _link(capsys.readouterr().out)
    c = new_client()
    assert c.post("/api/password-links/check", json={"token": first}).status_code == 404
    assert c.post("/api/password-links/check", json={"token": second}).json()["purpose"] == "setup"  # 还没设过密码
    c.post("/api/password-links/use", json={"token": second, "password": "admin-pass-1"})
    cli.main(["reset-link", "--phone", "13800000009"])
    assert (
        c.post("/api/password-links/check", json={"token": _link(capsys.readouterr().out)}).json()["purpose"] == "reset"
    )


def test_reset_link_refuses_disabled(clean_db, fake_clock, capsys):
    cli.main(["create-admin", "--phone", "13800000009", "--name", "测试管理员"])
    with db.tx() as conn:
        conn.execute(sa.update(db.users).values(status="disabled"))
    assert cli.main(["reset-link", "--phone", "13800000009"]) == 1


def test_list_users(clean_db, fake_clock, capsys):
    assert cli.main(["list-users"]) == 0
    assert "还没有账号" in capsys.readouterr().out
    cli.main(["create-admin", "--phone", "13800000009", "--name", "测试管理员"])
    token = _link(capsys.readouterr().out)
    c = new_client()
    c.post("/api/password-links/use", json={"token": token, "password": "admin-pass-1"})
    assert c.post("/api/admin/users", json={"phone": "13900001234", "name": "测试成员"}).status_code == 201
    with db.tx() as conn:
        conn.execute(
            sa.insert(db.users).values(id=uuid.uuid4(), phone="13700005678", name="测试停用", status="disabled")
        )
    capsys.readouterr()
    assert cli.main(["list-users"]) == 0
    out = capsys.readouterr().out
    lines = out.strip().splitlines()
    assert lines[0] == "姓名\t手机尾号\t角色\t状态"
    assert set(lines[1:4]) == {
        "测试管理员\t0009\t管理员\t正常",
        "测试成员\t1234\t成员\t待设密码",
        "测试停用\t5678\t成员\t已停用",
    }
    assert lines[4] == "共 3 个账号"
    # 不打印完整手机号、密码哈希、令牌
    for secret in ("13800000009", "13900001234", "13700005678", "$argon2", "$scrypt", token):
        assert secret not in out
