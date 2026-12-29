"""数据库：SQLAlchemy 2 Core（不用 ORM 会话），psycopg 3。

表结构以 `server/migrations/` 里的迁移为准；这里的 Table 定义只给查询用，和迁移保持一致
（tests/test_migrations.py 用 Alembic 的 compare_metadata 核对两边没有偏差）。

隔离：所有业务表都带 user_id；子表指向父表用 (user_id, 父表 id) 组合外键，
数据库层面就保证挂不到别人的行程、记账、车补、存档上。

加锁顺序（全仓库统一，避免两个请求各拿一把、互等对方而死锁）：
    login_failures（按手机号）→ users（多行时按 id 升序；FOR NO KEY UPDATE）→ password_links → sessions
业务表父先子后：trips → car_trips → entries → attachments（多行时按 id 升序）。附件的上传、改、删（PR-N）：
附件 id 的 advisory lock（上传、删除）→ 记账 FOR UPDATE → 附件 FOR UPDATE → 同一个事务里重算记账金额。
记账挂到行程上前对行程加 FOR KEY SHARE，删行程时 FOR UPDATE 行程再锁它下面的车补、记账；
改行程用 FOR NO KEY UPDATE（不挡记账挂上来）。
记车补、改车补同理：要挂的行程 FOR KEY SHARE → 车补 FOR UPDATE → 它的过路费记账 FOR UPDATE（同一个事务里改，PR-C）；
删车补：车补 FOR UPDATE → 过路费记账 FOR UPDATE，再级联删附件。
结算生成（PR-D，app/settlement.py）：REPEATABLE READ 事务里先 pg_try_advisory_xact_lock（每人每月一把，
拿不到直接返回「正在生成」，从不等待，所以不会和别的锁互等）→ 只读业务表（快照，不加行锁）→ 插 settlements
（唯一约束 (user_id, month, version) 兜底）。存档只插不改不删。建下载链接：只读 settlements → 插 download_links。
argon2 哈希一律在事务外先算好再进事务（app/auth/passwords.py），不在持锁、占连接时算。
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from . import config

metadata = sa.MetaData()

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(12, 2)
KM = sa.Numeric(8, 1)


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True)


def _user_id() -> sa.Column:
    return sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


users = sa.Table(
    "users",
    metadata,
    _id(),
    sa.Column("phone", sa.Text, nullable=False, unique=True),
    sa.Column("password_hash", sa.Text),
    sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("status", sa.Text, nullable=False, server_default="invited"),
    sa.Column("name", sa.Text, nullable=False, server_default=""),
    sa.Column("dept", sa.Text, nullable=False, server_default=""),
    sa.Column("title", sa.Text, nullable=False, server_default=""),
    sa.Column("phone_display", sa.Text, nullable=False, server_default=""),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Column("last_login_at", TS),
    sa.CheckConstraint("status IN ('invited', 'active', 'disabled')", name="users_status"),
    sa.CheckConstraint("phone ~ '^1[0-9]{10}$'", name="users_phone"),
)

password_links = sa.Table(
    "password_links",
    metadata,
    _id(),
    sa.Column("token_hash", sa.Text, nullable=False, unique=True),
    _user_id(),
    sa.Column("purpose", sa.Text, nullable=False),
    sa.Column("expires_at", TS, nullable=False),
    sa.Column("used_at", TS),
    sa.Column("revoked_at", TS),
    sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.CheckConstraint("purpose IN ('setup', 'reset')", name="password_links_purpose"),
    sa.Index("password_links_user_id", "user_id"),
)

sessions = sa.Table(
    "sessions",
    metadata,
    _id(),
    sa.Column("token_hash", sa.Text, nullable=False, unique=True),
    _user_id(),
    sa.Column("expires_at", TS, nullable=False),
    sa.Column("user_agent", sa.Text, nullable=False, server_default=""),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Column("last_seen_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Index("sessions_user_id", "user_id"),
)

# 按手机号计连续失败（不存在的手机号也照样计，防止试探账号是否存在）
login_failures = sa.Table(
    "login_failures",
    metadata,
    sa.Column("phone", sa.Text, primary_key=True),
    sa.Column("failed_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("locked_until", TS),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
)

trips = sa.Table(
    "trips",
    metadata,
    _id(),
    _user_id(),
    sa.Column("region", sa.Text, nullable=False),
    sa.Column("start_date", sa.Date, nullable=False),
    sa.Column("end_date", sa.Date, nullable=False),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    # 选填的行程摘要（PR-U，迁移 0006）：导出时写在这个行程第一行的摘要格
    sa.Column("summary", sa.Text, nullable=False, server_default=""),
    sa.CheckConstraint("end_date >= start_date", name="trips_dates"),
    sa.CheckConstraint("btrim(region) <> ''", name="trips_region"),
    sa.UniqueConstraint("user_id", "id", name="trips_user_id_id"),
    sa.Index("trips_user_id_start_date", "user_id", "start_date"),
)

car_trips = sa.Table(
    "car_trips",
    metadata,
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
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    sa.CheckConstraint("end_date >= start_date", name="car_trips_dates"),
    sa.CheckConstraint("km > 0", name="car_trips_km"),
    sa.CheckConstraint("amap_oneway_km IS NULL OR amap_oneway_km > 0", name="car_trips_amap_oneway_km"),
    sa.CheckConstraint("km_source IN ('manual', 'amap', 'amap_edited')", name="car_trips_km_source"),
    # 行程删除时连带删车补（plan.md L6-6）
    sa.ForeignKeyConstraint(
        ["user_id", "trip_id"], ["trips.user_id", "trips.id"], ondelete="CASCADE", name="car_trips_trip_fk"
    ),
    sa.UniqueConstraint("user_id", "id", name="car_trips_user_id_id"),
    sa.Index("car_trips_user_id_start_date", "user_id", "start_date"),
    sa.Index("car_trips_trip_id", "trip_id"),
)

entries = sa.Table(
    "entries",
    metadata,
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
    # 过路费记账指向车补（plan.md L4、L5）；车补删了它也删
    sa.Column("car_trip_id", UUID(as_uuid=True)),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    # 迁移 0004（PR-N）：manual = 四项手填（旧记账、过路费）；attachments = 四项由服务端按附件金额汇总
    # （ledger.recompute_amounts，附件每次变动在同一个事务里重算）。unpriced_count：没金额的发票张数，> 0 即待补
    sa.Column("amount_mode", sa.Text, nullable=False, server_default="manual"),
    sa.Column("unpriced_count", sa.Integer, nullable=False, server_default="0"),
    # 还在 uploading 的附件张数（PR-N Codex 第 2 轮）：> 0 即待补「附件没传完」，不会只按传上的一部分结算。
    # 和 unpriced_count 一样是派生值：附件每次变动在同一个事务里（锁着这笔记账）按附件行重算
    sa.Column("uploading_count", sa.Integer, nullable=False, server_default="0"),
    sa.CheckConstraint("mode IN ('trip', 'local')", name="entries_mode"),
    sa.CheckConstraint("amount_mode IN ('manual', 'attachments')", name="entries_amount_mode"),
    sa.CheckConstraint("unpriced_count >= 0", name="entries_unpriced_count"),
    sa.CheckConstraint("uploading_count >= 0", name="entries_uploading_count"),
    sa.CheckConstraint(
        "(mode = 'trip' AND trip_id IS NOT NULL) OR "
        "(mode = 'local' AND trip_id IS NULL AND client IS NOT NULL AND btrim(client) <> '')",
        name="entries_mode_fields",
    ),
    sa.CheckConstraint(
        "amt_transport >= 0 AND amt_lodging >= 0 AND amt_entertain >= 0 AND amt_office >= 0",
        name="entries_amounts_nonneg",
    ),
    # 四项全 0 = 「待补」（先记后补，迁移 0002 去掉了 entries_amounts_sum）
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
    sa.Index("entries_user_id_date", "user_id", "date"),
    sa.Index("entries_trip_id", "trip_id"),
    sa.Index("entries_car_trip_id", "car_trip_id"),
)

# 取消标记（迁移 0003，PR-M）：删过的记账 id（含删除时还不存在的），之后不许再用它建记账。
# PR-N 起删附件也记在这里（附件 id 是 uuid，不会和记账 id 撞）：删过的附件 id 不许再传上来
entry_tombstones = sa.Table(
    "entry_tombstones",
    metadata,
    sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("id", UUID(as_uuid=True), nullable=False),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.PrimaryKeyConstraint("user_id", "id", name="entry_tombstones_pkey"),
)

attachments = sa.Table(
    "attachments",
    metadata,
    _id(),
    _user_id(),
    sa.Column("entry_id", UUID(as_uuid=True)),
    sa.Column("car_trip_id", UUID(as_uuid=True)),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("orig_name", sa.Text, nullable=False, server_default=""),
    # 文件的 4 列：uploading（登记了、文件还没传上，迁移 0004）时是 NULL，stored 必须有
    sa.Column("mime", sa.Text),
    sa.Column("size", sa.BigInteger),
    sa.Column("sha256", sa.Text),
    sa.Column("storage_key", sa.Text, unique=True),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    # PDF / OFD 电子发票的发票号码（上传时从文字层读，读不出是 NULL）：查重复报销用（迁移 0002）
    sa.Column("invoice_no", sa.Text),
    # 这张票（或凭证）计入哪一列、多少钱（迁移 0004，PR-N）：只在 amount_mode='attachments' 的记账上有值。
    # 发票没金额 = 标红 + 整笔待补；凭证没金额 = 不计入。amount_source：parsed 识别值原样 / manual 手填或改过
    sa.Column("category", sa.Text),
    sa.Column("amount", MONEY),
    sa.Column("amount_source", sa.Text),
    # uploading：保存记账时登记的、文件还没传上（类别和金额已经在行上）；stored：文件已存好（迁移 0004，PR-N）
    sa.Column("status", sa.Text, nullable=False, server_default="stored"),
    sa.CheckConstraint("status IN ('uploading', 'stored')", name="attachments_status"),
    sa.CheckConstraint(
        "status = 'uploading' OR "
        "(mime IS NOT NULL AND size IS NOT NULL AND sha256 IS NOT NULL AND storage_key IS NOT NULL)",
        name="attachments_file",
    ),
    sa.CheckConstraint("status = 'stored' OR entry_id IS NOT NULL", name="attachments_uploading_entry"),
    # 恰好挂在一笔记账或一条车补上（plan.md L6-10）；发票、其他凭证挂记账，导航截图挂车补
    sa.CheckConstraint("num_nonnulls(entry_id, car_trip_id) = 1", name="attachments_one_owner"),
    sa.CheckConstraint(
        "(entry_id IS NOT NULL AND kind IN ('invoice', 'other')) OR (car_trip_id IS NOT NULL AND kind = 'nav')",
        name="attachments_kind",
    ),
    sa.CheckConstraint("size >= 0", name="attachments_size"),
    sa.CheckConstraint(
        "category IS NULL OR category IN ('amt_transport', 'amt_lodging', 'amt_entertain', 'amt_office')",
        name="attachments_category",
    ),
    sa.CheckConstraint("amount IS NULL OR amount > 0", name="attachments_amount"),
    sa.CheckConstraint(
        "amount_source IS NULL OR amount_source IN ('parsed', 'manual')", name="attachments_amount_source"
    ),
    sa.CheckConstraint(
        "(amount IS NULL) = (amount_source IS NULL) AND (amount IS NULL OR category IS NOT NULL)",
        name="attachments_amount_fields",
    ),
    sa.CheckConstraint(
        "entry_id IS NOT NULL OR (amount IS NULL AND category IS NULL)", name="attachments_nav_no_amount"
    ),
    sa.ForeignKeyConstraint(
        ["user_id", "entry_id"], ["entries.user_id", "entries.id"], ondelete="CASCADE", name="attachments_entry_fk"
    ),
    sa.ForeignKeyConstraint(
        ["user_id", "car_trip_id"],
        ["car_trips.user_id", "car_trips.id"],
        ondelete="CASCADE",
        name="attachments_car_trip_fk",
    ),
    sa.Index("attachments_user_id", "user_id"),
    sa.Index("attachments_user_id_invoice_no", "user_id", "invoice_no"),
    sa.Index("attachments_entry_id", "entry_id"),
    sa.Index("attachments_car_trip_id", "car_trip_id"),
)

settings = sa.Table(
    "settings",
    metadata,
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("value", sa.Text, nullable=False),
    sa.Column("updated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
)

settlements = sa.Table(
    "settlements",
    metadata,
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
    # 主报销单可能拆成多张（plan.md Q3），按顺序存每张 xlsx 的存储位置
    sa.Column("xlsx_keys", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    sa.Column("docx_key", sa.Text),
    sa.Column("zip_key", sa.Text, nullable=False),
    # 发票打印版 PDF（PR-Y）；这个月没有附件、没排出来、或是更早的存档时为空
    sa.Column("print_key", sa.Text),
    sa.Column("overflow", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="settlements_month"),
    sa.CheckConstraint("version >= 1", name="settlements_version"),
    sa.CheckConstraint("jsonb_typeof(xlsx_keys) = 'array'", name="settlements_xlsx_keys"),
    sa.UniqueConstraint("user_id", "month", "version", name="settlements_user_month_version"),
    sa.UniqueConstraint("user_id", "id", name="settlements_user_id_id"),
)

# 「办公费」那一列按结算月的显示名（PR-O，迁移 0005）。没有这一行 = 默认「办公费」
month_labels = sa.Table(
    "month_labels",
    metadata,
    _user_id(),
    sa.Column("month", sa.Text, nullable=False),
    sa.Column("office_label", sa.Text, nullable=False),
    sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    sa.PrimaryKeyConstraint("user_id", "month", name="month_labels_pkey"),
    sa.CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="month_labels_month"),
    sa.CheckConstraint("char_length(office_label) BETWEEN 1 AND 8", name="month_labels_office_label"),
)

download_links = sa.Table(
    "download_links",
    metadata,
    _id(),
    sa.Column("token_hash", sa.Text, nullable=False, unique=True),
    _user_id(),
    sa.Column("settlement_id", UUID(as_uuid=True), nullable=False),
    # zip / docx / xlsx（多张主报销单时由 PR11 定具体写法）
    sa.Column("file", sa.Text, nullable=False),
    sa.Column("expires_at", TS, nullable=False),
    sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    sa.ForeignKeyConstraint(
        ["user_id", "settlement_id"],
        ["settlements.user_id", "settlements.id"],
        ondelete="CASCADE",
        name="download_links_settlement_fk",
    ),
    sa.Index("download_links_user_id", "user_id"),
    sa.Index("download_links_settlement_id", "settlement_id"),
)


# ---------------------------------------------------------------------------
# 连接

_engine: sa.Engine | None = None
_engine_lock = threading.Lock()


def sa_url(url: str) -> str:
    """DATABASE_URL 可以写 postgresql:// 或 postgresql+psycopg://，统一成 psycopg 3 驱动。"""
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def engine() -> sa.Engine:
    global _engine
    if _engine is None:
        # 加锁：冷启动时并发的第一批请求（线程池里的同步接口）只建一个连接池，连接总数才守得住 ≤ 5
        with _engine_lock:
            if _engine is None:
                # 连接池最多 5 个（plan.md 内存账）：常驻 3 个，高峰多开 2 个。
                # hide_parameters：出错时日志里不带 SQL 参数（口令哈希、令牌哈希、表头内容）
                _engine = sa.create_engine(
                    sa_url(config.database_url()),
                    pool_size=3,
                    max_overflow=2,
                    pool_pre_ping=True,
                    pool_recycle=1800,
                    hide_parameters=True,
                )
    return _engine


def reset_engine() -> None:
    """测试用：换库后丢掉旧连接池。"""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None


@contextmanager
def tx() -> Iterator[sa.Connection]:
    """一个事务：正常退出提交，抛异常回滚。"""
    with engine().begin() as conn:
        yield conn
