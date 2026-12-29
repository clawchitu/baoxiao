"""PR-Y（黄总 12/29）：存档多一份发票打印版 PDF。

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-29

只给 settlements 加一列可空的存储位置，已有存档是空的（那几版没有这个文件，重新生成就有）。
回滚：`alembic downgrade 0006` 删掉这一列（zip 里的那份还在，单独下载没有了）。
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("settlements", sa.Column("print_key", sa.Text))


def downgrade() -> None:
    op.drop_column("settlements", "print_key")
