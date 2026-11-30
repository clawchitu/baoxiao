"""一次建全部表（plan.md 第二部分改过的数据模型；PR-A）。

Revision ID: 0001
Revises:
Create Date: 2026-11-30

回滚：`alembic downgrade base` 删掉这里建的全部表（只在还没有正式数据时用；上线后迁移只加不删，
回滚应用版本不需要动库，见 deploy/README.md「回滚」）。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(12, 2)
KM = sa.Numeric(8, 1)


def _id():
    return sa.Column("id", UUID(as_uuid=True), primary_key=True)


def _user_id():
    return sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def _created():
    return sa.Column("created_at", TS, nullable=False, server_default=sa.func.now())


def _updated():
    return sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "users",
        _id(),
        sa.Column("phone", sa.Text, nullable=False, unique=True),
        sa.Column("password_hash", sa.Text),
        sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.Text, nullable=False, server_default="invited"),
        sa.Column("name", sa.Text, nullable=False, server_default=""),
        sa.Column("dept", sa.Text, nullable=False, server_default=""),
        sa.Column("title", sa.Text, nullable=False, server_default=""),
        sa.Column("phone_display", sa.Text, nullable=False, server_default=""),
        _created(),
        sa.Column("last_login_at", TS),
        sa.CheckConstraint("status IN ('invited', 'active', 'disabled')", name="users_status"),
        sa.CheckConstraint("phone ~ '^1[0-9]{10}$'", name="users_phone"),
    )

    op.create_table(
        "password_links",
        _id(),
        sa.Column("token_hash", sa.Text, nullable=False, unique=True),
        _user_id(),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS),
        sa.Column("revoked_at", TS),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _created(),
        sa.CheckConstraint("purpose IN ('setup', 'reset')", name="password_links_purpose"),
    )
    op.create_index("password_links_user_id", "password_links", ["user_id"])

    op.create_table(
        "sessions",
        _id(),
        sa.Column("token_hash", sa.Text, nullable=False, unique=True),
        _user_id(),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("user_agent", sa.Text, nullable=False, server_default=""),
        _created(),
        sa.Column("last_seen_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("sessions_user_id", "sessions", ["user_id"])

    op.create_table(
        "login_failures",
        sa.Column("phone", sa.Text, primary_key=True),
        sa.Column("failed_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("locked_until", TS),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "trips",
        _id(),
        _user_id(),
        sa.Column("region", sa.Text, nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        _created(),
        _updated(),
        sa.CheckConstraint("end_date >= start_date", name="trips_dates"),
        sa.CheckConstraint("btrim(region) <> ''", name="trips_region"),
        sa.UniqueConstraint("user_id", "id", name="trips_user_id_id"),
    )
    op.create_index("trips_user_id_start_date", "trips", ["user_id", "start_date"])

    op.create_table(
        "car_trips",
        _id(),
        _user_id(),
        sa.Column("trip_id", UUID(as_uuid=True)),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("origin", sa.Text, nullable=False),
        sa.Column("destination", sa.Text, nullable=False),
        sa.Column("round_trip", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("km", KM, nullable=False),
        sa.Column("km_source", sa.Text, nullable=False, server_default="manual"),
        sa.Column("amap_oneway_km", KM),
        sa.Column("work_content", sa.Text, nullable=False, server_default=""),
        sa.Column("remark", sa.Text, nullable=False, server_default=""),
        _created(),
        _updated(),
        sa.CheckConstraint("end_date >= start_date", name="car_trips_dates"),
        sa.CheckConstraint("km > 0", name="car_trips_km"),
        sa.CheckConstraint("amap_oneway_km IS NULL OR amap_oneway_km > 0", name="car_trips_amap_oneway_km"),
        sa.CheckConstraint("km_source IN ('manual', 'amap', 'amap_edited')", name="car_trips_km_source"),
        sa.ForeignKeyConstraint(
            ["user_id", "trip_id"], ["trips.user_id", "trips.id"], ondelete="CASCADE", name="car_trips_trip_fk"
        ),
        sa.UniqueConstraint("user_id", "id", name="car_trips_user_id_id"),
    )
    op.create_index("car_trips_user_id_start_date", "car_trips", ["user_id", "start_date"])
    op.create_index("car_trips_trip_id", "car_trips", ["trip_id"])

    op.create_table(
        "entries",
        _id(),
        _user_id(),
        sa.Column("mode", sa.Text, nullable=False),
        sa.Column("trip_id", UUID(as_uuid=True)),
        sa.Column("client", sa.Text),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("amt_transport", MONEY, nullable=False, server_default="0"),
        sa.Column("amt_lodging", MONEY, nullable=False, server_default="0"),
        sa.Column("amt_entertain", MONEY, nullable=False, server_default="0"),
        sa.Column("amt_office", MONEY, nullable=False, server_default="0"),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("car_trip_id", UUID(as_uuid=True)),
        _created(),
        _updated(),
        sa.CheckConstraint("mode IN ('trip', 'local')", name="entries_mode"),
        sa.CheckConstraint(
            "(mode = 'trip' AND trip_id IS NOT NULL) OR "
            "(mode = 'local' AND trip_id IS NULL AND client IS NOT NULL AND btrim(client) <> '')",
            name="entries_mode_fields",
        ),
        sa.CheckConstraint(
            "amt_transport >= 0 AND amt_lodging >= 0 AND amt_entertain >= 0 AND amt_office >= 0",
            name="entries_amounts_nonneg",
        ),
        sa.CheckConstraint("amt_transport + amt_lodging + amt_entertain + amt_office > 0", name="entries_amounts_sum"),
        sa.ForeignKeyConstraint(
            ["user_id", "trip_id"], ["trips.user_id", "trips.id"], ondelete="CASCADE", name="entries_trip_fk"
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "car_trip_id"],
            ["car_trips.user_id", "car_trips.id"],
            ondelete="CASCADE",
            name="entries_car_trip_fk",
        ),
        sa.UniqueConstraint("user_id", "id", name="entries_user_id_id"),
    )
    op.create_index("entries_user_id_date", "entries", ["user_id", "date"])
    op.create_index("entries_trip_id", "entries", ["trip_id"])
    op.create_index("entries_car_trip_id", "entries", ["car_trip_id"])

    op.create_table(
        "attachments",
        _id(),
        _user_id(),
        sa.Column("entry_id", UUID(as_uuid=True)),
        sa.Column("car_trip_id", UUID(as_uuid=True)),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("orig_name", sa.Text, nullable=False, server_default=""),
        sa.Column("mime", sa.Text, nullable=False),
        sa.Column("size", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("storage_key", sa.Text, nullable=False, unique=True),
        _created(),
        sa.CheckConstraint("num_nonnulls(entry_id, car_trip_id) = 1", name="attachments_one_owner"),
        sa.CheckConstraint(
            "(entry_id IS NOT NULL AND kind IN ('invoice', 'other')) OR (car_trip_id IS NOT NULL AND kind = 'nav')",
            name="attachments_kind",
        ),
        sa.CheckConstraint("size >= 0", name="attachments_size"),
        sa.ForeignKeyConstraint(
            ["user_id", "entry_id"], ["entries.user_id", "entries.id"], ondelete="CASCADE", name="attachments_entry_fk"
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "car_trip_id"],
            ["car_trips.user_id", "car_trips.id"],
            ondelete="CASCADE",
            name="attachments_car_trip_fk",
        ),
    )
    op.create_index("attachments_user_id", "attachments", ["user_id"])
    op.create_index("attachments_entry_id", "attachments", ["entry_id"])
    op.create_index("attachments_car_trip_id", "attachments", ["car_trip_id"])

    settings = op.create_table(
        "settings",
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("updated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.bulk_insert(settings, [{"key": "car_rate_per_km", "value": "1.5"}])

    op.create_table(
        "settlements",
        _id(),
        _user_id(),
        sa.Column("month", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("remark", sa.Text, nullable=False, server_default=""),
        sa.Column("header_snapshot", JSONB, nullable=False),
        sa.Column("car_rate", sa.Numeric(8, 2), nullable=False),
        sa.Column("rows_snapshot", JSONB, nullable=False),
        sa.Column("totals", JSONB, nullable=False),
        sa.Column("data_hash", sa.Text, nullable=False),
        sa.Column("xlsx_keys", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("docx_key", sa.Text),
        sa.Column("zip_key", sa.Text, nullable=False),
        sa.Column("overflow", sa.Boolean, nullable=False, server_default=sa.false()),
        _created(),
        sa.CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="settlements_month"),
        sa.CheckConstraint("version >= 1", name="settlements_version"),
        sa.CheckConstraint("jsonb_typeof(xlsx_keys) = 'array'", name="settlements_xlsx_keys"),
        sa.UniqueConstraint("user_id", "month", "version", name="settlements_user_month_version"),
        sa.UniqueConstraint("user_id", "id", name="settlements_user_id_id"),
    )

    op.create_table(
        "download_links",
        _id(),
        sa.Column("token_hash", sa.Text, nullable=False, unique=True),
        _user_id(),
        sa.Column("settlement_id", UUID(as_uuid=True), nullable=False),
        sa.Column("file", sa.Text, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        _created(),
        sa.ForeignKeyConstraint(
            ["user_id", "settlement_id"],
            ["settlements.user_id", "settlements.id"],
            ondelete="CASCADE",
            name="download_links_settlement_fk",
        ),
    )
    op.create_index("download_links_user_id", "download_links", ["user_id"])
    op.create_index("download_links_settlement_id", "download_links", ["settlement_id"])


def downgrade() -> None:
    for t in (
        "download_links",
        "settlements",
        "settings",
        "attachments",
        "entries",
        "car_trips",
        "trips",
        "login_failures",
        "sessions",
        "password_links",
        "users",
    ):
        op.drop_table(t)
