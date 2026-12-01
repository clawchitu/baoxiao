"""PR-M：取消标记（entry_tombstones）。

逐笔确认里点「不要」时，建记账的请求可能还在路上（前端已经断网报错，服务端还没提交）。删除先到、建记账后到，
就会留下一笔用户不要的账。删除记账（不管这笔在不在）时记下 (user_id, id)；之后用这个 id 建记账一律拒绝（409）。

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01

只加一张表，不改已有的表和数据。回滚：`alembic downgrade 0002` 删掉这张表（取消标记丢了只是又允许用那些 id 建记账）。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entry_tombstones",
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("user_id", "id", name="entry_tombstones_pkey"),
    )


def downgrade() -> None:
    op.drop_table("entry_tombstones")
