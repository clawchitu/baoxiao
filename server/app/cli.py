"""命令行入口：python -m app.cli <命令>。

- migrate：跑数据库迁移（PR5 接上 Alembic；在那之前只检查能连上库）。
"""

import os
import sys

import psycopg


def _dsn() -> str:
    url = os.environ["DATABASE_URL"]
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def migrate() -> int:
    with psycopg.connect(_dsn(), connect_timeout=10) as conn:
        db, user = conn.execute("select current_database(), current_user").fetchone()
    print(f"migrate：已连上 {db}（{user}），没有新的迁移")
    return 0


COMMANDS = {"migrate": migrate}


def main(argv: list[str]) -> int:
    if len(argv) < 1 or argv[0] not in COMMANDS:
        print("用法：python -m app.cli {" + ",".join(COMMANDS) + "}", file=sys.stderr)
        return 2
    return COMMANDS[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
