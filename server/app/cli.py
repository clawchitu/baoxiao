"""命令行入口：python -m app.cli <命令>。

- migrate：跑数据库迁移（alembic upgrade head）；已经是最新时输出「没有新的迁移」。
- create-admin --phone <11 位> --name <姓名>：建第一个管理员，打印一次性设置密码链接（只在终端里显示）。
- reset-link --phone <11 位>：给已有账号出一条新的设置密码链接（之前没用过的作废）。
- list-users：列出全部账号（姓名、手机号后四位、角色、状态），不打印完整手机号和任何密码、令牌。
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

import sqlalchemy as sa

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def alembic_config():
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def _current_heads(conn: sa.Connection) -> set[str]:
    from alembic.runtime.migration import MigrationContext

    return set(MigrationContext.configure(conn).get_current_heads())


def migrate(_: argparse.Namespace) -> int:
    from alembic import command
    from alembic.script import ScriptDirectory

    from . import db

    cfg = alembic_config()
    target = set(ScriptDirectory.from_config(cfg).get_heads())
    eng = db.engine()
    with eng.connect() as conn:
        dbname, user = conn.execute(sa.text("select current_database(), current_user")).one()
        before = _current_heads(conn)
    if before == target:
        print(f"migrate：已连上 {dbname}（{user}），没有新的迁移（当前 {','.join(sorted(before))}）")
        return 0
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    with eng.connect() as conn:
        after = _current_heads(conn)
    print(
        f"migrate：已连上 {dbname}（{user}），从 {','.join(sorted(before)) or '空库'} 升级到 {','.join(sorted(after))}"
    )
    return 0


def _phone(raw: str) -> str:
    from .users import normalize_phone

    p = normalize_phone(raw)
    if p is None:
        raise SystemExit("手机号要 11 位，1 开头")
    return p


def create_admin(args: argparse.Namespace) -> int:
    from . import clock, db
    from .auth import links
    from .users import HEADER_LIMITS

    phone = _phone(args.phone)
    name = args.name.strip()
    if not name or len(name) > HEADER_LIMITS["name"]:
        print(f"姓名不能为空，最多 {HEADER_LIMITS['name']} 个字", file=sys.stderr)
        return 1
    u = db.users
    with db.tx() as conn:
        if conn.execute(sa.select(u.c.id).where(u.c.phone == phone)).first():
            print(f"{phone} 已经有账号了；要出新链接用 reset-link", file=sys.stderr)
            return 1
        uid = uuid.uuid4()
        conn.execute(
            sa.insert(u).values(id=uid, phone=phone, name=name, is_admin=True, status="invited", created_at=clock.now())
        )
        token = links.issue(conn, uid, "setup", None)
    print(f"已建管理员 {name}（{phone}）。设置密码链接（7 天内有效，只能用一次，只显示这一次）：")
    print(links.url_for(token))
    return 0


def reset_link(args: argparse.Namespace) -> int:
    from . import db
    from .auth import links

    phone = _phone(args.phone)
    u = db.users
    with db.tx() as conn:
        row = conn.execute(sa.select(u).where(u.c.phone == phone).with_for_update()).first()
        if row is None:
            print(f"{phone} 没有账号", file=sys.stderr)
            return 1
        if row.status == "disabled":
            print(f"{phone} 已停用，先在成员管理里启用", file=sys.stderr)
            return 1
        token = links.issue(conn, row.id, links.purpose_for(row.password_hash), None)
    print(f"{row.name}（{phone}）的新设置密码链接（7 天内有效，只能用一次，之前没用过的已作废）：")
    print(links.url_for(token))
    return 0


STATUS_TEXT = {"invited": "待设密码", "active": "正常", "disabled": "已停用"}


def list_users(_: argparse.Namespace) -> int:
    from . import db

    u = db.users
    with db.tx() as conn:
        rows = conn.execute(
            sa.select(u.c.name, u.c.phone, u.c.is_admin, u.c.status).order_by(u.c.created_at, u.c.phone)
        ).all()
    if not rows:
        print("还没有账号；先用 create-admin 建第一个管理员")
        return 0
    print("姓名\t手机尾号\t角色\t状态")
    for r in rows:
        print(f"{r.name}\t{r.phone[-4:]}\t{'管理员' if r.is_admin else '成员'}\t{STATUS_TEXT.get(r.status, r.status)}")
    print(f"共 {len(rows)} 个账号")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="跑数据库迁移").set_defaults(fn=migrate)
    a = sub.add_parser("create-admin", help="建管理员并打印设置密码链接")
    a.add_argument("--phone", required=True)
    a.add_argument("--name", required=True)
    a.set_defaults(fn=create_admin)
    r = sub.add_parser("reset-link", help="给已有账号出新的设置密码链接")
    r.add_argument("--phone", required=True)
    r.set_defaults(fn=reset_link)
    sub.add_parser("list-users", help="列出账号（姓名、手机号后四位、角色、状态）").set_defaults(fn=list_users)
    return p


def main(argv: list[str]) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        return args.fn(args)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
