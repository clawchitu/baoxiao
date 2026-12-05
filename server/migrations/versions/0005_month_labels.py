"""PR-O（黄总 12/5）：「办公费」这一列按结算月改名（month_labels）。

黄总把「办公费」那列当杂项列用（比如某个月是快递费），每个月按实际情况改个名。只改显示名：类别本身（amt_office）、
金额、识别默认值都不动。按「用户 + 结算月」存一行；没有这一行就是默认的「办公费」。

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05

只加一张表，不改已有的表和数据。回滚：`alembic downgrade 0004` 删掉这张表（改过的名字丢了，导出回到「办公费」；
已生成的存档文件不受影响）。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "month_labels",
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("month", sa.Text, nullable=False),
        sa.Column("office_label", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("user_id", "month", name="month_labels_pkey"),
        sa.CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="month_labels_month"),
        sa.CheckConstraint("char_length(office_label) BETWEEN 1 AND 8", name="month_labels_office_label"),
    )


def downgrade() -> None:
    op.drop_table("month_labels")
