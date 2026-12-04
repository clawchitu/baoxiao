"""PR-N（黄总 12/1）：一行（一笔记账）挂多张发票，金额按发票汇总。

- attachments 加 category / amount / amount_source：这张票（或凭证）计入哪一列、多少钱、识别的还是手填的；
- entries 加 amount_mode（manual 手填 / attachments 按附件汇总）、unpriced_count（没金额的发票张数，> 0 即待补）
  和 uploads_open（客户端声明还没传完的附件张数，> 0 即待补「附件没传完」；
  每真插入一张减 1，传完或用户明确放弃时清 0）。
  amount_mode='attachments' 的记账，amt_* 由服务端在附件变动的同一个事务里重算写回（app/ledger.py recompute_amounts），
  结算、导出、统计照旧只读 amt_*。

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01

已有数据不转换：现有记账一律 amount_mode='manual'（列默认值），amt_* 不变；附件三列都是 NULL。
回滚：`alembic downgrade 0003` 删掉这 6 列和约束。amt_* 留着最后一次汇总的值，旧代码当手填金额读，
结算 / 导出 / 统计结果不变；丢的是每张票的金额和类别。降级前先查
`SELECT id FROM entries WHERE unpriced_count > 0 OR uploads_open > 0`：
这些在旧代码里不再算待补（有一部分金额时会进结算），先补上金额或删掉。代码回滚必须和 downgrade 一起做。
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CATEGORIES = "('amt_transport', 'amt_lodging', 'amt_entertain', 'amt_office')"


def upgrade() -> None:
    op.add_column("attachments", sa.Column("category", sa.Text))
    op.add_column("attachments", sa.Column("amount", sa.Numeric(12, 2)))
    op.add_column("attachments", sa.Column("amount_source", sa.Text))
    op.create_check_constraint("attachments_category", "attachments", f"category IS NULL OR category IN {CATEGORIES}")
    op.create_check_constraint("attachments_amount", "attachments", "amount IS NULL OR amount > 0")
    op.create_check_constraint(
        "attachments_amount_source", "attachments", "amount_source IS NULL OR amount_source IN ('parsed', 'manual')"
    )
    op.create_check_constraint(
        "attachments_amount_fields",
        "attachments",
        "(amount IS NULL) = (amount_source IS NULL) AND (amount IS NULL OR category IS NOT NULL)",
    )
    op.create_check_constraint(
        "attachments_nav_no_amount", "attachments", "entry_id IS NOT NULL OR (amount IS NULL AND category IS NULL)"
    )
    op.add_column("entries", sa.Column("amount_mode", sa.Text, nullable=False, server_default="manual"))
    op.add_column("entries", sa.Column("unpriced_count", sa.Integer, nullable=False, server_default="0"))
    op.create_check_constraint("entries_amount_mode", "entries", "amount_mode IN ('manual', 'attachments')")
    op.create_check_constraint("entries_unpriced_count", "entries", "unpriced_count >= 0")
    op.add_column("entries", sa.Column("uploads_open", sa.Integer, nullable=False, server_default="0"))
    op.create_check_constraint("entries_uploads_open", "entries", "uploads_open >= 0")


def downgrade() -> None:
    op.drop_constraint("entries_uploads_open", "entries", type_="check")
    op.drop_column("entries", "uploads_open")
    op.drop_constraint("entries_unpriced_count", "entries", type_="check")
    op.drop_constraint("entries_amount_mode", "entries", type_="check")
    op.drop_column("entries", "unpriced_count")
    op.drop_column("entries", "amount_mode")
    for name in (
        "attachments_nav_no_amount",
        "attachments_amount_fields",
        "attachments_amount_source",
        "attachments_amount",
        "attachments_category",
    ):
        op.drop_constraint(name, "attachments", type_="check")
    op.drop_column("attachments", "amount_source")
    op.drop_column("attachments", "amount")
    op.drop_column("attachments", "category")
