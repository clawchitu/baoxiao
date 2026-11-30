"""e2e 用：把 DATABASE_URL 指的库迁移到最新并清空所有表（web/e2e/global-setup.ts 调）。

只许对库名里带 e2e 或 test 的库跑，防止误清正式库。用法（server 目录下）：
    DATABASE_URL=… uv run python -m tests.tools.e2e_reset_db
"""

import sys

import sqlalchemy as sa

from app import cli, db


def main() -> int:
    with db.engine().connect() as conn:
        name = conn.execute(sa.text("select current_database()")).scalar_one()
    if "e2e" not in name and "test" not in name:
        print(f"拒绝清空库 {name}：库名里要带 e2e 或 test", file=sys.stderr)
        return 2
    if cli.main(["migrate"]) != 0:
        return 1
    names = ", ".join(t.name for t in db.metadata.sorted_tables)
    with db.tx() as conn:
        conn.execute(sa.text(f"TRUNCATE {names} CASCADE"))
        conn.execute(sa.insert(db.settings).values(key="car_rate_per_km", value="1.5"))
    print(f"已清空 {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
