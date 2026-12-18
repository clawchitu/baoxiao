"""记账相关的公共函数：金额解析和格式、行程和记账转 JSON、附件计数、为规则核心取数。

金额一律 Decimal（CLAUDE.md）：前端提交字符串（"450.50"），这里校验后存 numeric(12,2)，返回也是字符串。
补贴、过夜、归属月一律调 `app.rules`（PR3），不另写一套。
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Iterable
from decimal import Decimal

import sqlalchemy as sa

from . import clock, db, rules
from .errors import ApiError, not_found

ZERO = Decimal("0")
AMOUNT_FIELDS = ("amt_transport", "amt_lodging", "amt_entertain", "amt_office")
AMOUNT_LABELS = {"amt_transport": "交通费", "amt_lodging": "住宿费", "amt_entertain": "招待费", "amt_office": "办公费"}
# 只认 ASCII 数字（Python 的 \d 会匹配全角和别的文字的数字），最多两位小数；单项上限 1 亿以内
_AMOUNT_RE = re.compile(r"^[0-9]{1,8}(\.[0-9]{1,2})?$")
_MONTH_RE = re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])$")  # 和日期范围一致：2000–2099
DATE_MIN = dt.date(2000, 1, 1)
DATE_MAX = dt.date(2099, 12, 31)
REGION_MAX = 50
CLIENT_MAX = 50
DESCRIPTION_MAX = 100


def parse_id(raw: str) -> uuid.UUID:
    """路径里的资源 id：不是合法 uuid 一律 404（和不存在、不是自己的一样）。"""
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise not_found() from None


def parse_amount(field: str, raw: str, label: str) -> Decimal:
    """一个金额框：空串算 0；只收不带符号的十进制数，最多两位小数（多了拒绝，plan.md PR7 验收）。"""
    s = raw.strip()
    if s == "":
        return ZERO
    if not _AMOUNT_RE.fullmatch(s):
        if re.fullmatch(r"[0-9]+\.[0-9]{3,}", s):
            msg = f"{label}最多两位小数"
        elif s.startswith("-"):
            msg = f"{label}不能是负数"
        elif re.fullmatch(r"[0-9]{9,}(\.[0-9]*)?", s):
            msg = f"{label}太大了"
        else:
            msg = f"{label}要填数字"
        raise ApiError(422, "invalid", msg, fields=[field])
    return Decimal(s)


def office_label(conn: sa.Connection, user_id: uuid.UUID, month: str) -> str:
    """「办公费」那一列这个结算月的显示名（PR-O）；没改过就是「办公费」。"""
    ml = db.month_labels
    got = conn.execute(
        sa.select(ml.c.office_label).where(ml.c.user_id == user_id, ml.c.month == month)
    ).scalar_one_or_none()
    return got or AMOUNT_LABELS["amt_office"]


def amount_label(conn: sa.Connection, user_id: uuid.UUID, field: str, date: dt.date) -> str:
    """这一笔的某一类在页面上叫什么：办公费按这一笔的结算月显示改过的名字（报错也用它，别再写死，PR-V）。"""
    if field == "amt_office":
        return office_label(conn, user_id, rules.month_of(date))
    return AMOUNT_LABELS[field]


def money_str(v: Decimal) -> str:
    return str(rules.money(Decimal(v)))


def parse_month(raw: str | None, today: dt.date) -> str:
    if raw is None or raw == "":
        return rules.month_of(today)
    if not _MONTH_RE.fullmatch(raw):
        raise ApiError(422, "invalid", "月份不对（格式 YYYY-MM，2000–2099 年）", fields=["month"])
    return raw


def month_bounds(month: str) -> tuple[dt.date, dt.date]:
    """[月初, 下月初)"""
    y, m = int(month[:4]), int(month[5:7])
    start = dt.date(y, m, 1)
    end = dt.date(y + (m == 12), m % 12 + 1, 1)
    return start, end


def check_date(field: str, label: str, v: dt.date) -> dt.date:
    if not DATE_MIN <= v <= DATE_MAX:
        raise ApiError(422, "invalid", f"{label}不对", fields=[field])
    return v


def clean_text(field: str, label: str, raw: str, limit: int, *, required: bool) -> str:
    v = raw.strip()
    if required and not v:
        raise ApiError(422, "invalid", f"请填{label}", fields=[field])
    if len(v) > limit:
        raise ApiError(422, "invalid", f"{label}最多 {limit} 个字", fields=[field])
    return v


# ---------------------------------------------------------------------------
# 行程


def to_rule_trip(t) -> rules.Trip:
    return rules.Trip(
        id=str(t.id),
        region=t.region,
        start_date=t.start_date,
        end_date=t.end_date,
        created_at=t.created_at,
        summary=t.summary,
    )


def subsidy_info(start: dt.date, end: dt.date) -> dict:
    """过夜、补贴、归属月：全部用 PR3 的规则函数。"""
    t = rules.Trip(id="-", region="-", start_date=start, end_date=end, created_at=dt.datetime.min)
    month = rules.subsidy_month(t)
    return {
        "nights": rules.nights(start, end),
        "subsidy": money_str(rules.subsidy(t)),
        "subsidy_month": month,
        "cross_month": rules.month_of(start) != month,
    }


def trip_json(t) -> dict:
    return {
        "id": str(t.id),
        "region": t.region,
        "start_date": t.start_date.isoformat(),
        "end_date": t.end_date.isoformat(),
        "summary": t.summary,
        **subsidy_info(t.start_date, t.end_date),
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


def get_trip(conn: sa.Connection, user_id: uuid.UUID, trip_id: uuid.UUID, *, lock: str | None = None):
    """lock：None 不加锁；"update" 删行程时用（FOR UPDATE）；"no_key_update" 改行程（不挡记账挂上来）；
    "key_share" 记账要挂到这个行程上时用（挡住同时进行的删除，不会在写库时撞外键变成 500）。"""
    q = sa.select(db.trips).where(db.trips.c.user_id == user_id, db.trips.c.id == trip_id)
    if lock == "update":
        q = q.with_for_update()
    elif lock == "no_key_update":
        q = q.with_for_update(key_share=True)  # FOR NO KEY UPDATE
    elif lock == "key_share":
        q = q.with_for_update(read=True, key_share=True)
    row = conn.execute(q).first()
    if row is None:
        raise ApiError(404, "not_found", "行程不存在")
    return row


# ---------------------------------------------------------------------------
# 记账


def entry_total(e) -> Decimal:
    return sum((getattr(e, f) for f in AMOUNT_FIELDS), ZERO)


def is_pending(e) -> bool:
    """这一笔是不是待补（和 not_pending 同一口径）：四项金额都是 0、有发票没填金额，或附件没传完。"""
    return entry_total(e) == 0 or e.unpriced_count > 0 or e.uploading_count > 0


def pending_reason(e) -> str | None:
    """待补的原因，不是待补返回 None：uploading 附件没传完（优先，传完了金额才全）/ unpriced 有发票没金额 /
    no_amount 没填金额。"""
    if e.uploading_count > 0:
        return "uploading"
    if e.unpriced_count > 0:
        return "unpriced"
    return "no_amount" if entry_total(e) == 0 else None


def not_pending():
    """SQL 条件：不是「待补」——至少一项金额 > 0，没有缺金额的发票（PR-N：unpriced_count = 0），
    附件都传完了（uploading_count = 0）。
    待补的记账不进 build_rows（结算、导出、统计、首页合计），它的发票也就不计数、不打包；不会出现只算了一部分的记账。"""
    e = db.entries
    return sa.and_(sa.or_(*(e.c[f] != 0 for f in AMOUNT_FIELDS)), e.c.unpriced_count == 0, e.c.uploading_count == 0)


def month_pending(conn: sa.Connection, user_id: uuid.UUID, month: str) -> list[dict]:
    """结算月里待补的记账（四项金额都是 0、有发票没填金额，或附件没传完），按日期排：
    结算页逐条列出（带原因），点进去补。"""
    start, end = month_bounds(month)
    e, t = db.entries, db.trips
    rows = conn.execute(
        sa.select(e, t.c.region)
        .select_from(e.outerjoin(t, sa.and_(t.c.id == e.c.trip_id, t.c.user_id == user_id)))
        .where(e.c.user_id == user_id, e.c.date >= start, e.c.date < end, sa.not_(not_pending()))
        .order_by(e.c.date, e.c.created_at, e.c.id)
    ).all()
    counts = attachment_counts(conn, user_id, [x.id for x in rows])
    return [
        {
            "id": str(x.id),
            "date": x.date.isoformat(),
            "client": x.client,
            "region": x.region,
            "attachment_count": sum(counts.get(x.id, (0, 0))),
            "reason": pending_reason(x),
        }
        for x in rows
    ]


AMOUNT_CAP = Decimal("100000000")


def recompute_amounts(conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID):
    """按附件重算一笔记账的派生值（PR-N），写回 entries，返回更新后的行（不存在返回 None）：
    uploading_count（还没传上文件的附件张数，所有记账都算），以及按附件汇总的记账的四项金额和 unpriced_count。

    调用方在同一个事务里、改附件之前已经锁了这笔记账（FOR UPDATE，加锁顺序 entries → attachments），
    这里再锁一次无妨。amount_mode='manual'（旧记账、过路费）的金额不动。金额在库里按 numeric 精确求和（不经浮点），
    发票和凭证有金额的都计入；凭证没金额不计入，发票没金额计进 unpriced_count。
    还没传完的附件（uploading）登记时就带着类别和金额，一样计入：这一笔反正是待补（不进结算），
    页面上看到的是要报的全部金额。"""
    e, a = db.entries, db.attachments
    row = conn.execute(sa.select(e).where(e.c.user_id == user_id, e.c.id == entry_id).with_for_update()).first()
    if row is None:
        return row
    uploading = conn.execute(
        sa.select(sa.func.count()).where(a.c.user_id == user_id, a.c.entry_id == entry_id, a.c.status == "uploading")
    ).scalar_one()
    if row.amount_mode != "attachments":
        if row.uploading_count == uploading:
            return row
        return conn.execute(
            sa.update(e)
            .where(e.c.user_id == user_id, e.c.id == entry_id)
            .values(uploading_count=uploading)
            .returning(e)
        ).one()
    sums = dict(
        conn.execute(
            sa.select(a.c.category, sa.func.sum(a.c.amount))
            .where(a.c.user_id == user_id, a.c.entry_id == entry_id, a.c.amount.is_not(None))
            .group_by(a.c.category)
        ).all()
    )
    unpriced = conn.execute(
        sa.select(sa.func.count()).where(
            a.c.user_id == user_id, a.c.entry_id == entry_id, a.c.kind == "invoice", a.c.amount.is_(None)
        )
    ).scalar_one()
    values = {f: rules.money(Decimal(sums.get(f) or ZERO)) for f in AMOUNT_FIELDS}
    for f, v in values.items():
        if v >= AMOUNT_CAP:
            label = amount_label(conn, user_id, f, row.date)
            raise ApiError(422, "invalid", f"这一笔的{label}加起来太大了", fields=[f])
    same_amounts = all(getattr(row, f) == v for f, v in values.items()) and row.unpriced_count == unpriced
    if same_amounts and row.uploading_count == uploading:
        return row
    stamp = {} if same_amounts else {"updated_at": clock.now()}
    return conn.execute(
        sa.update(e)
        .where(e.c.user_id == user_id, e.c.id == entry_id)
        .values(**values, unpriced_count=unpriced, uploading_count=uploading, **stamp)
        .returning(e)
    ).one()


def attachment_counts(conn: sa.Connection, user_id: uuid.UUID, entry_ids: Iterable[uuid.UUID]) -> dict:
    """{entry_id: (发票张数, 其他凭证张数)}"""
    ids = list(entry_ids)
    if not ids:
        return {}
    a = db.attachments
    rows = conn.execute(
        sa.select(
            a.c.entry_id,
            sa.func.count().filter(a.c.kind == "invoice").label("invoices"),
            sa.func.count().filter(a.c.kind == "other").label("others"),
        )
        # 只数文件已存好的（还没传完的不算单据张数，和结算一样）
        .where(a.c.user_id == user_id, a.c.entry_id.in_(ids), a.c.status == "stored")
        .group_by(a.c.entry_id)
    ).all()
    return {r.entry_id: (r.invoices, r.others) for r in rows}


def trip_brief(t) -> dict:
    return {
        "id": str(t.id),
        "region": t.region,
        "start_date": t.start_date.isoformat(),
        "end_date": t.end_date.isoformat(),
    }


def entry_json(e, counts: tuple[int, int] = (0, 0), trip=None) -> dict:
    return {
        "id": str(e.id),
        "mode": e.mode,
        "trip_id": str(e.trip_id) if e.trip_id else None,
        "trip": trip_brief(trip) if trip is not None else None,
        "client": e.client,
        "date": e.date.isoformat(),
        **{f: money_str(getattr(e, f)) for f in AMOUNT_FIELDS},
        "total": money_str(entry_total(e)),
        "pending": is_pending(e),
        "pending_reason": pending_reason(e),
        "amount_mode": e.amount_mode,
        "unpriced_count": e.unpriced_count,
        "uploading_count": e.uploading_count,
        "description": e.description,
        "car_trip_id": str(e.car_trip_id) if e.car_trip_id else None,
        "invoice_count": counts[0],
        "other_count": counts[1],
        "created_at": e.created_at.isoformat(),
        "updated_at": e.updated_at.isoformat(),
    }


def totals_json(entries: Iterable, counts: dict) -> dict:
    """一组记账的四类小计、费用合计、发票和凭证张数（Decimal 累加）。

    和结算同一口径（PR-N）：待补的记账不算进金额和张数，只数笔数（pending_count），页面另外提示「另有 N 笔待补」。
    不然有一张发票没填金额的那笔会按已填的部分算进合计，和结算出来的对不上。"""
    sums = dict.fromkeys(AMOUNT_FIELDS, ZERO)
    inv = oth = pending = 0
    for e in entries:
        if is_pending(e):
            pending += 1
            continue
        for f in AMOUNT_FIELDS:
            sums[f] += getattr(e, f)
        c = counts.get(e.id, (0, 0))
        inv += c[0]
        oth += c[1]
    return {
        **{f: money_str(v) for f, v in sums.items()},
        "expense": money_str(sum(sums.values(), ZERO)),
        "invoice_count": inv,
        "other_count": oth,
        "pending_count": pending,
    }


def to_rule_entry(e) -> rules.Entry:
    return rules.Entry(
        id=str(e.id),
        mode=e.mode,
        date=e.date,
        created_at=e.created_at,
        trip_id=str(e.trip_id) if e.trip_id else None,
        client=e.client,
        amt_transport=e.amt_transport,
        amt_lodging=e.amt_lodging,
        amt_entertain=e.amt_entertain,
        amt_office=e.amt_office,
        description=e.description,
    )


def month_rows(conn: sa.Connection, user_id: uuid.UUID, month: str) -> list[rules.Row]:
    """结算月 `month` 的主报销单行：取数后交给 PR3 的 `build_rows`（policy 用生产默认 boss）。"""
    start, end = month_bounds(month)
    e, t, a = db.entries, db.trips, db.attachments
    ents = conn.execute(
        sa.select(e).where(e.c.user_id == user_id, e.c.date >= start, e.c.date < end, not_pending())
    ).all()
    trip_ids = {x.trip_id for x in ents if x.trip_id is not None}
    trip_rows = conn.execute(
        sa.select(t).where(
            t.c.user_id == user_id,
            sa.or_(t.c.id.in_(trip_ids), sa.and_(t.c.end_date >= start, t.c.end_date < end)),
        )
    ).all()
    atts = (
        conn.execute(
            sa.select(a.c.id, a.c.kind, a.c.entry_id).where(
                a.c.user_id == user_id, a.c.entry_id.in_([x.id for x in ents]), a.c.status == "stored"
            )
        ).all()
        if ents
        else []
    )
    return rules.build_rows(
        month,
        [to_rule_trip(x) for x in trip_rows],
        [to_rule_entry(x) for x in ents],
        [rules.Attachment(id=str(x.id), kind=x.kind, entry_id=str(x.entry_id)) for x in atts],
        policy="boss",
    )


def attachment_json(x) -> dict:
    return {
        "id": str(x.id),
        "entry_id": str(x.entry_id) if x.entry_id else None,
        "car_trip_id": str(x.car_trip_id) if x.car_trip_id else None,
        "kind": x.kind,
        "mime": x.mime,
        "size": x.size,
        "orig_name": x.orig_name,
        "created_at": x.created_at.isoformat(),
        "invoice_no": x.invoice_no,
        "category": x.category,
        "amount": money_str(x.amount) if x.amount is not None else None,
        "amount_source": x.amount_source,
        # uploading：登记了、文件还没传上（没有 mime、size，看不了）
        "status": x.status,
    }
