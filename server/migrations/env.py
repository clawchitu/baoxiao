"""Alembic 环境：连接串从 DATABASE_URL 读（和应用同一个），不用 alembic.ini。

入口是 `python -m app.cli migrate`（见 app/cli.py 的 alembic_config）。
"""

from alembic import context
from sqlalchemy import create_engine, pool

from app import config, db

target_metadata = db.metadata


def run_migrations_online() -> None:
    connectable = context.config.attributes.get("connection")
    if connectable is not None:
        context.configure(connection=connectable, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(db.sa_url(config.database_url()), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("不支持离线迁移")
run_migrations_online()
