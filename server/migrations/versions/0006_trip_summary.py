"""PR-U（黄总 12/11）：行程加一个选填的「摘要」。

填了就写在导出报销单这个行程第一行的摘要格（展开排法），不填就空着；只含补贴的行填了就用它代替「出差补贴」等默认字样。

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11

只给 trips 加一列，默认空字符串，已有行程不受影响。回滚：`alembic downgrade 0005` 删掉这一列（填过的摘要丢了，
导出第一行回到空着；已生成的存档文件不受影响）。
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("summary", sa.Text, nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("trips", "summary")
