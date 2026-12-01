"""允许记账四项金额全是 0（「待补」，先记后补；黄总 12/1 反馈，PR-G）：去掉 entries_amounts_sum。

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01

不能为负（entries_amounts_nonneg）照旧。待补的记账不进结算、导出和统计（app/ledger.py not_pending）。
回滚：`alembic downgrade 0001` 把约束加回来；库里已有待补记账时会失败，要先把它们补上金额或删掉。
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("entries_amounts_sum", "entries", type_="check")


def downgrade() -> None:
    op.create_check_constraint(
        "entries_amounts_sum", "entries", "amt_transport + amt_lodging + amt_entertain + amt_office > 0"
    )
