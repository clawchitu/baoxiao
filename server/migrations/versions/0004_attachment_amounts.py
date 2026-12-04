"""PR-N（黄总 12/1）：一行（一笔记账）挂多张发票，金额按发票汇总。

- attachments 加 category / amount / amount_source：这张票（或凭证）计入哪一列、多少钱、识别的还是手填的；
- attachments 加 status（uploading 登记了还没传上文件 / stored 文件已存好）：保存记账时把要传的附件先登记成
  uploading 行（和记账同一个事务），文件传上来才填 mime / size / sha256 / storage_key（这 4 列改成可空，
  stored 的必须有）。类别、金额登记时就在行上，之后只由 PATCH 改；
- entries 加 amount_mode（manual 手填 / attachments 按附件汇总）、unpriced_count（没金额的发票张数，> 0 即待补）
  和 uploading_count（还在 uploading 的附件张数，> 0 即待补「附件没传完」）。后两个都是派生值，
  由 recompute_amounts 在附件每次变动的同一个事务里（锁着这笔记账）按附件行重算，不由客户端报。
  amount_mode='attachments' 的记账，amt_* 由服务端在附件变动的同一个事务里重算写回（app/ledger.py recompute_amounts），
  结算、导出、统计照旧只读 amt_*。

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01

已有数据不转换：现有记账一律 amount_mode='manual'（列默认值），amt_* 不变；附件三列都是 NULL。
回滚：`alembic downgrade 0003` 先按已存好的附件重算这些记账的 amt_*、删掉 uploading 行，再删掉新加的列和约束、
4 列改回非空。amt_* 留着最后一次汇总的值，旧代码当手填金额读，
结算 / 导出 / 统计结果不变；丢的是每张票的金额和类别。降级前先查
`SELECT id FROM entries WHERE unpriced_count > 0 OR uploading_count > 0`：
这些在旧代码里不再算待补（有一部分金额时会进结算），先补上金额或删掉。代码回滚必须和 downgrade 一起做。
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CATEGORIES = "('amt_transport', 'amt_lodging', 'amt_entertain', 'amt_office')"
AMOUNT_COLUMNS = ("amt_transport", "amt_lodging", "amt_entertain", "amt_office")
FILE_COLUMNS = ("mime", "size", "sha256", "storage_key")
FILE_CHECK = (
    "status = 'uploading' OR (mime IS NOT NULL AND size IS NOT NULL AND sha256 IS NOT NULL AND storage_key IS NOT NULL)"
)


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
    op.add_column("entries", sa.Column("uploading_count", sa.Integer, nullable=False, server_default="0"))
    op.create_check_constraint("entries_uploading_count", "entries", "uploading_count >= 0")
    op.add_column("attachments", sa.Column("status", sa.Text, nullable=False, server_default="stored"))
    for col in FILE_COLUMNS:
        op.alter_column("attachments", col, nullable=True)
    op.create_check_constraint("attachments_status", "attachments", "status IN ('uploading', 'stored')")
    op.create_check_constraint("attachments_file", "attachments", FILE_CHECK)
    op.create_check_constraint(
        "attachments_uploading_entry", "attachments", "status = 'stored' OR entry_id IS NOT NULL"
    )


def downgrade() -> None:
    # 没传完的附件旧代码不认识：先按已存好的附件重算这些记账的四项金额（登记时的金额不能留在 amt_* 里），再删掉
    stored_sum = (
        "COALESCE((SELECT sum(x.amount) FROM attachments x WHERE x.user_id = e.user_id AND x.entry_id = e.id "
        "AND x.status = 'stored' AND x.category = '{c}'), 0)"
    )
    op.execute(
        "UPDATE entries e SET "
        + ", ".join(f"{c} = " + stored_sum.format(c=c) for c in AMOUNT_COLUMNS)
        + " WHERE e.amount_mode = 'attachments' AND EXISTS (SELECT 1 FROM attachments y "
        "WHERE y.user_id = e.user_id AND y.entry_id = e.id AND y.status = 'uploading')"
    )
    op.execute("DELETE FROM attachments WHERE status = 'uploading'")
    for name in ("attachments_uploading_entry", "attachments_file", "attachments_status"):
        op.drop_constraint(name, "attachments", type_="check")
    for col in FILE_COLUMNS:
        op.alter_column("attachments", col, nullable=False)
    op.drop_column("attachments", "status")
    op.drop_constraint("entries_uploading_count", "entries", type_="check")
    op.drop_column("entries", "uploading_count")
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
