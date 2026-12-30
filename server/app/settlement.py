"""月度结算：取数、合计、能不能生成、data_hash、生成存档（plan.md PR10、L6-5、L6-12、L6-13、D3、D8、Q2、Q3；
design.md 第 6 节）。

给别处复用的入口（PR-F 统计页直接调，不另算一套）：
- `month_totals(conn, user_id, year, month)`：某人某月的主报销单行（PR3 `build_rows`，policy=boss）、四类小计、
  补贴、合计、单据张数，车补公里、当前标准、金额（PR3 `car_amount`，对总数四舍五入到分）。
- `load_month(conn, user_id, "YYYY-MM")` + `totals_of(data)`：同上，分两步（预览、生成也走这两步）。

生成（`generate`）在一个 REPEATABLE READ 事务里：先拿「这个人这个月」的 advisory lock（拿不到直接返回「正在生成」，
不排队）→ 读一份快照 → 填 xlsx（超过 21 行拆多张）、docx（有车补才有）→ 打 zip（写磁盘临时文件，附件流式拷入）
→ 产物进存储 → 插一条 settlements（version = 该月最大版本 + 1，唯一约束兜底）→ 提交。中途失败删掉已存进去的产物。
存进去的产物不再改动；「下载原存档」直接给这些文件（字节不变，不重算）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import car, clock, db, ledger, rules, storage
from .errors import ApiError
from .export import invoice_print, package, templates
from .export.docx import fill_car_docx, note_text, place_text, plain_number, time_text
from .export.rmb import upper_car_form, upper_xlsx_template
from .export.xlsx import OFFICE_DEFAULT, fill_xlsx
from .export.xlsx import totals as sheet_totals
from .routes.attachments import EXT_OF_MIME

log = logging.getLogger(__name__)
ZERO = Decimal("0")
REMARK_MAX = 100
LINK_FILES_RE = r"^(zip|docx|pdf|xlsx([2-9]|[1-9][0-9])?)$"
MEDIA = {
    "zip": "application/zip",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
s_t = db.settlements


# ---------------------------------------------------------------------------
# 取数


@dataclass(frozen=True)
class Header:
    """表头四项（「我的」里填的）。"""

    name: str
    dept: str
    title: str
    phone: str

    def json(self) -> dict:
        return {"name": self.name, "dept": self.dept, "title": self.title, "phone_display": self.phone}


@dataclass(frozen=True)
class MonthData:
    """一个月参与结算的全部数据（库里的行），和由它算出的主报销单行。"""

    month: str
    trips: list  # 交给 build_rows 的行程：本月记账挂的 + 返回日在本月的
    entries: list  # 日期在本月、不是待补的记账，按（日期、建立时间、id）排
    attachments: list  # 本月记账的发票 / 其他凭证 + 本月车补的导航截图，按（建立时间、id）排
    car_trips: list  # 结束日在本月的车补，按（开始日、建立时间、id）排
    rate: Decimal  # 当前车补标准（L6-13）
    rows: list[rules.Row]
    office_label: str = OFFICE_DEFAULT  # 「办公费」那一列这个月的显示名（PR-O）

    @property
    def has_main(self) -> bool:
        return bool(self.rows)

    @property
    def has_car(self) -> bool:
        return bool(self.car_trips)


def load_header(conn: sa.Connection, user_id: uuid.UUID) -> Header:
    u = db.users
    r = conn.execute(sa.select(u.c.name, u.c.dept, u.c.title, u.c.phone_display).where(u.c.id == user_id)).one()
    return Header(r.name.strip(), r.dept.strip(), r.title.strip(), r.phone_display.strip())


def load_month(conn: sa.Connection, user_id: uuid.UUID, month: str) -> MonthData:
    start, end = ledger.month_bounds(month)
    e, t, a = db.entries, db.trips, db.attachments
    ents = conn.execute(
        sa.select(e)
        .where(e.c.user_id == user_id, e.c.date >= start, e.c.date < end, ledger.not_pending())
        .order_by(e.c.date, e.c.created_at, e.c.id)
    ).all()
    trip_ids = {x.trip_id for x in ents if x.trip_id is not None}
    trip_rows = conn.execute(
        sa.select(t)
        .where(
            t.c.user_id == user_id,
            sa.or_(t.c.id.in_(trip_ids), sa.and_(t.c.end_date >= start, t.c.end_date < end)),
        )
        .order_by(t.c.created_at, t.c.id)
    ).all()
    cars = car.month_car_trips(conn, user_id, month)
    entry_ids = [x.id for x in ents]
    car_ids = [x.id for x in cars]
    owners = []
    if entry_ids:
        owners.append(a.c.entry_id.in_(entry_ids))
    if car_ids:
        owners.append(a.c.car_trip_id.in_(car_ids))
    atts = (
        conn.execute(
            # 只要文件已存好的（还没传完的那笔是待补，本来也不在 entry_ids 里）
            sa.select(a)
            .where(a.c.user_id == user_id, sa.or_(*owners), a.c.status == "stored")
            .order_by(a.c.created_at, a.c.id)
        ).all()
        if owners
        else []
    )
    rows = rules.build_rows(
        month,
        [ledger.to_rule_trip(x) for x in trip_rows],
        [ledger.to_rule_entry(x) for x in ents],
        [rules.Attachment(id=str(x.id), kind=x.kind, entry_id=str(x.entry_id)) for x in atts if x.entry_id],
        policy="boss",
    )
    return MonthData(month, trip_rows, ents, atts, cars, car.get_rate(conn), rows, office_label(conn, user_id, month))


# ---------------------------------------------------------------------------
# 「办公费」那一列按结算月改名（PR-O，黄总 12/5）：只是显示名，类别（amt_office）、金额、识别默认值都不动

OFFICE_LABEL_MAX = 8
# 不能和表上别的固定文字重名（导出的表头会重复；PR #19 Opus 第 1 轮补上小计、合计、摘要、地区、日期）
OTHER_HEADERS = ("交通费", "住宿费", "招待费", "出差补助", "小计", "合计", "摘要", "地区", "日期")


office_label = ledger.office_label


def clean_office_label(raw: str) -> str:
    """去掉首尾空白，空的当默认；1–8 个字，不能有换行和控制字符，不能和别的列同名。"""
    v = raw.strip()
    if not v:
        return OFFICE_DEFAULT
    if any(unicodedata.category(ch).startswith("C") for ch in v):
        raise ApiError(422, "invalid", "名称里不能有换行或特殊字符", fields=["label"])
    if len(v) > OFFICE_LABEL_MAX:
        raise ApiError(422, "invalid", f"名称最多 {OFFICE_LABEL_MAX} 个字", fields=["label"])
    if v in OTHER_HEADERS:
        raise ApiError(422, "invalid", f"不能和「{v}」那一列同名", fields=["label"])
    return v


def set_office_label(conn: sa.Connection, user_id: uuid.UUID, month: str, label: str) -> str:
    """存这个月的名字；改回默认就删掉那一行。返回存下的名字。"""
    ml = db.month_labels
    if label == OFFICE_DEFAULT:
        conn.execute(sa.delete(ml).where(ml.c.user_id == user_id, ml.c.month == month))
        return label
    stmt = pg_insert(ml).values(user_id=user_id, month=month, office_label=label, updated_at=clock.now())
    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[ml.c.user_id, ml.c.month],
            set_={"office_label": stmt.excluded.office_label, "updated_at": stmt.excluded.updated_at},
        )
    )
    return label


# ---------------------------------------------------------------------------
# 合计（PR-F 统计页复用）


@dataclass(frozen=True)
class MonthTotals:
    month: str
    rows: list[rules.Row]
    transport: Decimal
    lodging: Decimal
    entertain: Decimal
    office: Decimal
    expense: Decimal  # 四类合计（不含补贴）
    subsidy: Decimal
    total: Decimal  # 主报销单合计 = 费用 + 补贴
    invoice_count: int  # 单据张数（只数发票，各张报销单加起来）
    other_count: int
    row_count: int
    sheet_count: int
    car_trip_count: int
    car_km: Decimal
    car_rate: Decimal  # 当前标准
    car_amount: Decimal
    nav_count: int
    office_label: str  # 「办公费」那一列这个月的显示名（统计页用，PR-V）


def _car_rows(data: MonthData) -> list[rules.CarTrip]:
    return [
        rules.CarTrip(
            start_date=x.start_date,
            end_date=x.end_date,
            origin=x.origin,
            destination=x.destination,
            km=Decimal(x.km),
            round_trip=x.round_trip,
            work_content=x.work_content,
            remark=x.remark,
        )
        for x in data.car_trips
    ]


def totals_of(data: MonthData) -> MonthTotals:
    rows = data.rows
    cats = [sum((getattr(r, f) for r in rows), ZERO) for f in ("transport", "lodging", "entertain", "office")]
    subsidy = sum((r.subsidy for r in rows), ZERO)
    km = rules.car_km_total(_car_rows(data))
    return MonthTotals(
        month=data.month,
        rows=rows,
        transport=rules.money(cats[0]),
        lodging=rules.money(cats[1]),
        entertain=rules.money(cats[2]),
        office=rules.money(cats[3]),
        expense=rules.money(sum(cats, ZERO)),
        subsidy=rules.money(subsidy),
        total=rules.money(sum((r.subtotal for r in rows), ZERO)),
        invoice_count=sum(r.invoice_count for r in rows),
        other_count=sum(1 for x in data.attachments if x.kind == "other"),
        # 报销单上实际占的行数（PR-T：一个行程可能占几行）；拆成几张按 split_sheets 算，一个行程不拆开
        row_count=rules.line_count(rows, rules.current_layout()),
        sheet_count=len(rules.split_sheets(data.month, rows)),
        car_trip_count=len(data.car_trips),
        car_km=km,
        car_rate=data.rate,
        car_amount=rules.car_amount(km, data.rate),
        nav_count=sum(1 for x in data.attachments if x.kind == "nav"),
        office_label=data.office_label,
    )


def month_totals(conn: sa.Connection, user_id: uuid.UUID, year: int, month: int) -> MonthTotals:
    """某人某月的结算数字（预览、生成、首页以外的统计页都按这个口径）。"""
    m = f"{year:04d}-{month:02d}"
    ledger.month_bounds(m)  # 月份不对直接报错
    return totals_of(load_month(conn, user_id, m))


# ---------------------------------------------------------------------------
# 能不能生成（L6-5、L6-12）


def problems(data: MonthData, header: Header) -> list[dict]:
    """不能生成的原因；空列表 = 能生成。

    L6-5：主报销单有行才出 xlsx，有车补才出 docx，两者都没有才拒绝「该月没有消费记录」。
    L6-12：姓名、部门没填不让生成（两张表的表头都要）；本月有车补时职务、电话没填也不让生成。"""
    if not data.has_main and not data.has_car:
        return [{"code": "empty", "message": "该月没有消费记录", "fields": []}]
    out = []
    what = "报销单和车补单" if data.has_main and data.has_car else ("报销单" if data.has_main else "车补单")
    checks = [("header_main", what, (("name", "姓名", header.name), ("dept", "部门", header.dept)))]
    if data.has_car:
        checks.append(
            ("header_car", "车补单", (("title", "职务", header.title), ("phone_display", "电话", header.phone)))
        )
    for code, target, fields in checks:
        missing = [(f, label) for f, label, v in fields if not v]
        if missing:
            labels = "、".join(label for _, label in missing)
            out.append(
                {
                    "code": code,
                    "message": f"{labels}没填，不能生成{target}，请先到「我的」里填",
                    "fields": [f for f, _ in missing],
                }
            )
    return out


# ---------------------------------------------------------------------------
# data_hash：参与计算的全部数据的规范化 JSON 的 sha256，用来判断「存档后有改动」


def _ts(v: dt.datetime) -> str:
    return v.astimezone(dt.UTC).isoformat()


def _s(v) -> str | None:
    return None if v is None else str(v)


# 导出文件的版本：同样的数据生成的文件变了就加一，旧存档一律显示「有改动」，用户能重新生成一版
# v2（PR-N）：行按录入先后、工作表名是结算月、zip 带文件夹条目、附件编号跟着行走
# v3（PR-T）：出差行改成行程名一行 + 每条摘要一行、地区等列纵向合并
# v4（PR-W）：摘要列按文字定宽、去掉表格框外的核对数字
# v5（PR-X）：导出的字号调大一号
# v6（PR-Z）：车补单恢复成调大之前的样子
# v7（PR-AA）：报销单里字体字号统一
# v8（PR-Y）：多一份发票打印版 PDF
HASH_VERSION = 8


def data_hash(data: MonthData, header: Header) -> str:
    """行程、记账、附件（id / kind / sha256）、车补、表头、标准。备注不算（它是生成时填的，不是「数据」）。
    车补标准、职务、电话只在本月有车补时才算进去：改标准不该让没有车补的月份都变成「有改动」。"""
    doc: dict = {
        "v": HASH_VERSION,
        # 摘要排法也算进去：以后换方案（A ↔ B），旧存档同样显示「有改动」（PR-T 两路评审建议）
        "layout": rules.layout_key(),
        "month": data.month,
        "header": {"name": header.name, "dept": header.dept},
        "trips": sorted(
            (
                {
                    "id": str(x.id),
                    "region": x.region,
                    "start": x.start_date.isoformat(),
                    "end": x.end_date.isoformat(),
                    "created": _ts(x.created_at),
                    # 行程摘要（PR-U）：只在填了时算进去，没填的旧存档不会因为多了这个键变成「有改动」
                    **({"summary": x.summary} if x.summary else {}),
                }
                for x in data.trips
            ),
            key=lambda d: d["id"],
        ),
        "entries": sorted(
            (
                {
                    "id": str(x.id),
                    "mode": x.mode,
                    "trip": _s(x.trip_id),
                    "client": x.client,
                    "date": x.date.isoformat(),
                    **{f: ledger.money_str(getattr(x, f)) for f in ledger.AMOUNT_FIELDS},
                    "desc": x.description,
                    "car": _s(x.car_trip_id),
                    "created": _ts(x.created_at),
                }
                for x in data.entries
            ),
            key=lambda d: d["id"],
        ),
        "attachments": sorted(
            (
                {
                    "id": str(x.id),
                    "kind": x.kind,
                    "sha256": x.sha256,
                    "mime": x.mime,
                    "entry": _s(x.entry_id),
                    "car": _s(x.car_trip_id),
                    "created": _ts(x.created_at),
                }
                for x in data.attachments
            ),
            key=lambda d: d["id"],
        ),
        "cars": sorted(
            (
                {
                    "id": str(x.id),
                    "start": x.start_date.isoformat(),
                    "end": x.end_date.isoformat(),
                    "origin": x.origin,
                    "destination": x.destination,
                    "round_trip": x.round_trip,
                    "km": car.plain(x.km),
                    "work": x.work_content,
                    "remark": x.remark,
                    "created": _ts(x.created_at),
                }
                for x in data.car_trips
            ),
            key=lambda d: d["id"],
        ),
    }
    if data.has_car:
        doc["header"].update(title=header.title, phone=header.phone)
        doc["rate"] = car.plain(data.rate)
    # 改过名才算进去（PR-O）：没改名的月份 hash 和以前一样，已有存档不会因为这次升级都变成「有改动」；
    # 改了名（导出的表头跟着变）就亮「有改动」
    if data.office_label != OFFICE_DEFAULT:
        doc["office_label"] = data.office_label
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def current_hash(conn: sa.Connection, user_id: uuid.UUID, month: str) -> str:
    return data_hash(load_month(conn, user_id, month), load_header(conn, user_id))


# ---------------------------------------------------------------------------
# 给前端的 JSON


def row_json(r: rules.Row, sheet: int) -> dict:
    m = ledger.money_str
    return {
        "kind": r.kind,
        "region": r.region,
        "date_text": r.date_text,
        "summary": r.summary,
        "transport": m(r.transport),
        "lodging": m(r.lodging),
        "entertain": m(r.entertain),
        "office": m(r.office),
        "subsidy": m(r.subsidy),
        "subtotal": m(r.subtotal),
        "invoice_count": r.invoice_count,
        "entry_ids": list(r.entry_ids),
        "trip_id": r.trip_id,
        "sheet": sheet,
        # 报销单上这一行实际占的几行的摘要（PR-T：出差行是行程名 + 每条摘要一行）
        "summary_lines": [x.summary for x in rules.row_lines(r, rules.current_layout())],
    }


def _nav_counts(data: MonthData) -> dict:
    out: dict = {}
    for x in data.attachments:
        if x.kind == "nav":
            out[x.car_trip_id] = out.get(x.car_trip_id, 0) + 1
    return out


def car_rows_json(data: MonthData) -> list[dict]:
    navs = _nav_counts(data)
    out = []
    for x, c in zip(data.car_trips, _car_rows(data), strict=True):
        out.append(
            {
                "id": str(x.id),
                "start_date": x.start_date.isoformat(),
                "end_date": x.end_date.isoformat(),
                "time": time_text(c.start_date, c.end_date),
                "place": place_text(c),
                "km": plain_number(c.km),
                "work": c.work_content.strip(),
                "note": note_text(c),
                "round_trip": c.round_trip,
                "nav_count": navs.get(x.id, 0),
            }
        )
    return out


def subsidy_lines(data: MonthData) -> list[dict]:
    """补贴算式：本月每个有补贴的行程「地区 出发→返回 N 晚 × 80 = X」，跨月的带标记（D4：只是界面标签）。"""
    trips = {str(x.id): x for x in data.trips}
    out = []
    for r in data.rows:
        if r.subsidy == 0 or r.trip_id is None:
            continue
        t = trips[r.trip_id]
        out.append(
            {
                "trip_id": r.trip_id,
                "region": t.region,
                "start_date": t.start_date.isoformat(),
                "end_date": t.end_date.isoformat(),
                "nights": rules.nights(t.start_date, t.end_date),
                "per_night": ledger.money_str(rules.SUBSIDY_PER_NIGHT),
                "amount": ledger.money_str(r.subsidy),
                "cross_month": rules.month_of(t.start_date) != data.month,
                "subsidy_only": r.kind == "subsidy_only",
            }
        )
    return out


def sheets_json(data: MonthData) -> list[dict]:
    out = []
    for sh in rules.split_sheets(data.month, data.rows):
        t = sheet_totals(sh)
        out.append(
            {
                "index": sh.index,
                "filename": sh.filename,
                "row_count": rules.line_count(sh.rows, sh.layout),
                "invoice_count": sh.invoice_count,
                "totals": {k: ledger.money_str(v) for k, v in t.items()},
                "total_upper": upper_xlsx_template(t["D"]),
            }
        )
    return out


def totals_json(t: MonthTotals) -> dict:
    m = ledger.money_str
    return {
        "transport": m(t.transport),
        "lodging": m(t.lodging),
        "entertain": m(t.entertain),
        "office": m(t.office),
        "expense": m(t.expense),
        "subsidy": m(t.subsidy),
        "total": m(t.total),
        "total_upper": upper_xlsx_template(t.total),
        "invoice_count": t.invoice_count,
        "other_count": t.other_count,
        "nav_count": t.nav_count,
        "row_count": t.row_count,
        "sheet_count": t.sheet_count,
        "car_trip_count": t.car_trip_count,
        "km_total": car.plain(t.car_km),
        "car_rate": car.plain(t.car_rate),
        "car_amount": m(t.car_amount),
        "car_amount_upper": upper_car_form(t.car_amount) if t.car_trip_count else "",
    }


def overflow_message(t: MonthTotals) -> str | None:
    if t.sheet_count <= 1:
        return None
    return f"本月共 {t.row_count} 行，会拆成 {t.sheet_count} 张（每张最多 {rules.ROWS_PER_SHEET} 行）"


def rows_json(data: MonthData) -> list[dict]:
    return [row_json(r, sh.index) for sh in rules.split_sheets(data.month, data.rows) for r in sh.rows]


def preview_json(conn: sa.Connection, user_id: uuid.UUID, month: str) -> dict:
    data = load_month(conn, user_id, month)
    header = load_header(conn, user_id)
    t = totals_of(data)
    probs = problems(data, header)
    latest = conn.execute(
        sa.select(s_t).where(s_t.c.user_id == user_id, s_t.c.month == month).order_by(s_t.c.version.desc()).limit(1)
    ).first()
    return {
        "month": month,
        "header": header.json(),
        "office_label": data.office_label,
        "rows": rows_json(data),
        "sheets": sheets_json(data),
        "subsidies": subsidy_lines(data),
        "totals": totals_json(t),
        "overflow": overflow_message(t),
        "car": {"rows": car_rows_json(data)} if data.has_car else None,
        "outputs": {"xlsx": data.has_main, "docx": data.has_car},
        "can_generate": not probs,
        "problems": probs,
        # 待补（没填金额）的记账不算进这次报销单，生成前要用户确认（generate 的 include_pending_ack）
        "pending_entries": ledger.month_pending(conn, user_id, month),
        # 本月备注默认带出这个月上一版存档的备注（D8）
        "remark_default": latest.remark if latest is not None else "",
        "latest": brief_json(latest, changed=latest.data_hash != data_hash(data, header)) if latest else None,
    }


# ---------------------------------------------------------------------------
# 存档：文件清单、简要信息


def files_of(row) -> list[tuple[str, str, str]]:
    """一条存档能下的文件：(file 参数, 文件名, 存储位置)。主报销单多张时第 2 张起叫 xlsx2、xlsx3 …"""
    out = [("zip", package.zip_name(row.month), row.zip_key)]
    for i, key in enumerate(row.xlsx_keys, start=1):
        sheet = rules.Sheet(month=row.month, index=i, rows=())
        out.append(("xlsx" if i == 1 else f"xlsx{i}", sheet.filename, key))
    if row.docx_key:
        out.append(("docx", package.docx_name(row.month), row.docx_key))
    if row.print_key:
        out.append(("pdf", package.print_name(row.month), row.print_key))
    return out


def find_file(row, file: str) -> tuple[str, str, str] | None:
    return next((f for f in files_of(row) if f[0] == file), None)


def media_of(file: str) -> str:
    return MEDIA["xlsx" if file.startswith("xlsx") else file]


def brief_json(row, *, changed: bool | None = None) -> dict:
    t = row.totals
    return {
        "id": str(row.id),
        "month": row.month,
        "version": row.version,
        "created_at": row.created_at.isoformat(),
        "remark": row.remark,
        "total": t.get("total"),
        "row_count": t.get("row_count"),
        "invoice_count": t.get("invoice_count"),
        "sheet_count": len(row.xlsx_keys),
        "has_docx": row.docx_key is not None,
        "km_total": t.get("km_total"),
        "car_amount": t.get("car_amount"),
        "car_rate": car.plain(row.car_rate),
        "overflow": row.overflow,
        "changed": changed,
    }


def detail_json(row, *, changed: bool) -> dict:
    st = storage.storage()
    files = []
    for file, name, key in files_of(row):
        try:
            size = st.get(key).stat().st_size
        except (FileNotFoundError, storage.BadKey):
            size = None
        files.append({"file": file, "name": name, "size": size})
    return {
        **brief_json(row, changed=changed),
        "header": row.header_snapshot,
        "totals": row.totals,
        "files": files,
    }


# ---------------------------------------------------------------------------
# 生成


def _lock_key(user_id: uuid.UUID, month: str) -> int:
    """advisory lock 的键：「结算 + 用户 + 月份」的 sha256 取前 8 字节（有符号 bigint）。"""
    d = hashlib.sha256(f"settle:{user_id}:{month}".encode()).digest()
    return int.from_bytes(d[:8], "big", signed=True)


@contextmanager
def snapshot_tx() -> Iterator[sa.Connection]:
    """REPEATABLE READ：生成过程里的每条查询看到的是同一份数据（data_hash 和文件内容对得上）。统计（PR-F）也用它：
    一年 12 个月在同一个快照里算。"""
    with db.engine().connect() as conn:
        conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            yield conn


def busy() -> ApiError:
    return ApiError(409, "busy", "这个月正在生成，请稍等几秒再看「历史月份」")


def _entry_files(data: MonthData) -> list[package.EntryFiles]:
    """报销包里的附件按报销单的行走（PR-N，对齐黄总 11 月样例）：第 1 行的票编号在最前、连续，再第 2 行……；
    行内按这一行的记账在报销单上的先后（PR-T：出差行先是行程名那行的几笔，再按摘要行的日期顺序；见
    rules.line_entry_order），一笔里按上传先后。超过 21 行拆出去的行也在 data.rows 里，照样打包。"""
    trips = {x.id: x for x in data.trips}
    entries = {str(x.id): x for x in data.entries}
    by_entry: dict = {}
    for x in data.attachments:
        if x.entry_id is not None:
            by_entry.setdefault(x.entry_id, []).append(x)
    out = []
    layout = rules.current_layout()
    for row in data.rows:
        for eid in rules.line_entry_order(row, layout):
            e = entries[eid]
            atts = by_entry.get(e.id, [])
            if not atts:
                continue
            label = trips[e.trip_id].region if e.mode == "trip" else (e.client or "")
            out.append(
                package.EntryFiles(
                    label=label,
                    date=e.date,
                    files=tuple((str(a.id), a.kind, EXT_OF_MIME[a.mime], a.storage_key, a.sha256) for a in atts),
                    note=e.description or "",
                )
            )
    return out


def _car_files(data: MonthData) -> list[package.CarFiles]:
    by_car: dict = {}
    for x in data.attachments:
        if x.car_trip_id is not None:
            by_car.setdefault(x.car_trip_id, []).append(x)
    return [
        package.CarFiles(
            origin=c.origin,
            destination=c.destination,
            start_date=c.start_date,
            files=tuple((str(a.id), EXT_OF_MIME[a.mime], a.storage_key, a.sha256) for a in by_car[c.id]),
        )
        for c in data.car_trips
        if c.id in by_car
    ]


PRINT_GROUPS = {
    package.INVOICE_DIR: invoice_print.INVOICE,
    package.OTHER_DIR: invoice_print.OTHER,
    package.NAV_DIR: invoice_print.NAV,
}


def _print_items(st: storage.DiskStorage, layout: list[package.PackFile]) -> list[invoice_print.PrintItem]:
    out = []
    for f in layout:
        group = PRINT_GROUPS[f.arcname.split("/", 1)[0]]
        ext = f.key.rsplit(".", 1)[-1]
        out.append(invoice_print.PrintItem(group, str(st.get(f.key)), ext, f.arcname, f.no, f.label))
    return out


def _make_print(st: storage.DiskStorage, layout: list[package.PackFile], key: str) -> dict:
    """排发票打印版，存到 `key`（PR-Y）。返回记进存档的 {"pages", "skipped"}；没排出来、没存上时返回
    {"failed": True, "reason"}，`key` 那里不留文件：报销包照常生成（发票原件都在 zip 里），
    结果页写明要自己打印，不因为一张怪文件卡住报销。"""
    items = _print_items(st, layout)  # 附件文件不见了是另一回事，照常报错
    tmp = None
    try:
        tmp = st.temp_path()
        info = invoice_print.make(items, tmp, tmp.parent)
        _fsync(tmp)
        st.put(key, tmp)
        return info
    except (invoice_print.PrintFailed, OSError) as e:
        log.error("发票打印版没排出来：%s", e)
        storage.remove_files([key])  # 改名成功、目录没落盘时，文件已经在正式位置了
        return {"failed": True, "reason": getattr(e, "reason", "")}
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _fsync(path: Path) -> None:
    """文件内容先落盘再挪到正式位置、再提交存档行：提交之后断电，存档文件不会变成空的或半截的。"""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _put_bytes(st: storage.DiskStorage, key: str, data: bytes) -> None:
    tmp = st.temp_path()
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        st.put(key, tmp)
    finally:
        tmp.unlink(missing_ok=True)


class _LabelConflict(Exception):
    """可重复读的快照之后，这个月的列名被别的请求（比如同时发出的失焦保存）改过：这一轮写不进去，整轮重来。"""


class _PrintBusy(Exception):
    """别人正在排打印版：先把事务退掉（不占着数据库连接等），等到位子再整轮重来。"""


LABEL_RETRIES = 3


def generate(
    user_id: uuid.UUID,
    month: str,
    settlement_id: uuid.UUID,
    remark: str,
    *,
    pending_ack: bool = False,
    office_label: str | None = None,
) -> tuple[sa.Row, bool]:
    """生成一版存档。返回 (存档行, 是否新建)。同一个 id 重复提交（响应丢了再点）返回已有那条，不出第二版。

    office_label（已按 clean_office_label 校验过）：带上时在同一个事务里（拿到生成锁之后、读数据之前）先存成这个月的
    「办公费」列名，再用它生成——点生成时输入框里是什么，存档就是什么，中间别处改名也插不进来（PR #19 Codex 第 3 轮）。
    写列名时撞上别的请求刚改过同一行（可重复读的 serialization failure，输入后直接点生成时失焦保存常和它同时到），
    还没产出任何文件，整轮重来（新快照看得到那次改动，覆盖它就行），几次都撞上才回 409。

    不能生成时抛 422（problems 带全部原因）；同一个人同一个月已有一次生成在跑时抛 409 busy；
    这个月有待补的记账而没带 pending_ack 时抛 409 pending_entries（不能悄悄漏掉）。"""
    conflicts = 0
    with invoice_print.Slot() as slot:
        while conflicts < LABEL_RETRIES:
            try:
                return _generate(user_id, month, settlement_id, remark, pending_ack, office_label, slot)
            except _LabelConflict:
                conflicts += 1
            except _PrintBusy:
                slot.wait()  # 等到了或者放弃了，都不会再抛 _PrintBusy
    raise ApiError(409, "label_conflict", "这个月的列名刚在别处改过，请再点一次生成")


def _generate(
    user_id: uuid.UUID,
    month: str,
    settlement_id: uuid.UUID,
    remark: str,
    pending_ack: bool,
    office_label: str | None,
    slot: invoice_print.Slot,
) -> tuple[sa.Row, bool]:
    """generate 的一轮（见 generate）。"""
    st = storage.storage()
    stored: list[str] = []
    try:
        with snapshot_tx() as conn:
            got = conn.execute(sa.select(sa.func.pg_try_advisory_xact_lock(_lock_key(user_id, month)))).scalar_one()
            if not got:
                raise busy()
            existing = conn.execute(sa.select(s_t).where(s_t.c.user_id == user_id, s_t.c.id == settlement_id)).first()
            if existing is not None:
                if existing.month != month:
                    raise ApiError(409, "id_conflict", "存档编号冲突，请刷新页面后再生成")
                return existing, False
            if office_label is not None:
                try:
                    set_office_label(conn, user_id, month, office_label)
                except sa.exc.OperationalError as e:
                    # 可重复读：快照之后别处刚改了这个月的列名，这里写不了（serialization failure）
                    if getattr(e.orig, "sqlstate", None) != "40001":
                        raise
                    raise _LabelConflict from None
            if not pending_ack:
                pend = ledger.month_pending(conn, user_id, month)
                if pend:
                    raise ApiError(
                        409,
                        "pending_entries",
                        f"还有 {len(pend)} 笔没填金额（待补），不会算进这次报销单",
                        pending_entries=pend,
                    )
            header = load_header(conn, user_id)
            data = load_month(conn, user_id, month)
            probs = problems(data, header)
            if probs:
                raise ApiError(422, "cannot_generate", probs[0]["message"], problems=probs)
            layout = package.attachment_layout(_entry_files(data), _car_files(data))
            if layout and not slot.ready() and not slot.gave_up:
                raise _PrintBusy  # 还没写任何文件
            version = (
                conn.execute(
                    sa.select(sa.func.coalesce(sa.func.max(s_t.c.version), 0)).where(
                        s_t.c.user_id == user_id, s_t.c.month == month
                    )
                ).scalar_one()
                + 1
            )
            now = clock.now()
            today = now.date()
            t = totals_of(data)

            xlsx_keys: list[str] = []
            documents: list[tuple[str, Path]] = []
            sheets = rules.split_sheets(month, data.rows)
            xheader = rules.Header(name=header.name, dept=header.dept, remark=remark, office_label=data.office_label)
            for sh in sheets:
                key = storage.new_key(user_id, now, "xlsx")
                _put_bytes(st, key, fill_xlsx(templates.xlsx_template(), sh, xheader, today))
                stored.append(key)
                xlsx_keys.append(key)
                documents.append((sh.filename, st.get(key)))
            docx_key = None
            if data.has_car:
                docx_key = storage.new_key(user_id, now, "docx")
                cheader = rules.CarHeader(name=header.name, dept=header.dept, title=header.title, phone=header.phone)
                _put_bytes(
                    st, docx_key, fill_car_docx(templates.docx_template(), cheader, _car_rows(data), data.rate, today)
                )
                stored.append(docx_key)
                documents.append((package.docx_name(month), st.get(docx_key)))

            zip_key = storage.new_key(user_id, now, "zip")
            print_key = None
            print_info = None
            tmp = st.temp_path()
            try:
                try:
                    if layout and slot.held:
                        key = storage.new_key(user_id, now, "pdf")
                        stored.append(key)
                        print_info = _make_print(st, layout, key)
                        if "failed" not in print_info:
                            print_key = key
                            documents.append((package.print_name(month), st.get(key)))
                    elif layout:
                        log.error("发票打印版没排：等了 %s 秒还没轮到", invoice_print.SLOT_WAIT)
                        print_info = {
                            "failed": True,
                            "reason": f"别人也在生成，等了 {invoice_print.SLOT_WAIT} 秒没轮到",
                        }
                    package.write_zip(tmp, documents, layout, st.get, now, nav=data.has_car)
                except FileNotFoundError:
                    raise ApiError(
                        409, "file_missing", "有一张附件的文件读不到，请稍后重试；一直这样请联系管理员"
                    ) from None
                _fsync(tmp)
                st.put(zip_key, tmp)
            finally:
                tmp.unlink(missing_ok=True)
            stored.append(zip_key)

            totals = totals_json(t)
            totals["sheets"] = [
                {"index": x["index"], "row_count": x["row_count"], "invoice_count": x["invoice_count"]}
                for x in sheets_json(data)
            ]
            totals["print"] = print_info
            totals["files"] = [{"name": f.arcname, "sha256": f.sha256} for f in layout]
            row = conn.execute(
                sa.insert(s_t)
                .values(
                    id=settlement_id,
                    user_id=user_id,
                    month=month,
                    version=version,
                    remark=remark,
                    # 当时用的「办公费」列名也记下（PR-O）：存档详情按它显示，之后改名不影响
                    header_snapshot={**header.json(), "office_label": data.office_label},
                    car_rate=data.rate,
                    rows_snapshot={"rows": rows_json(data), "car": car_rows_json(data)},
                    totals=totals,
                    data_hash=data_hash(data, header),
                    xlsx_keys=xlsx_keys,
                    docx_key=docx_key,
                    zip_key=zip_key,
                    print_key=print_key,
                    overflow=t.sheet_count > 1,
                    created_at=now,
                )
                .returning(s_t)
            ).one()
        return row, True
    except sa.exc.IntegrityError:
        # 唯一约束兜底：同一个月的同一版本号（理论上 advisory lock 已经挡住），或者这个 id 被占了
        storage.remove_files(stored)
        with db.tx() as conn:
            mine = conn.execute(sa.select(s_t).where(s_t.c.user_id == user_id, s_t.c.id == settlement_id)).first()
        if mine is not None and mine.month == month:
            return mine, False
        if mine is None and _id_taken(settlement_id):
            raise ApiError(409, "id_conflict", "存档编号冲突，请刷新页面后再生成") from None
        raise busy() from None
    except BaseException:
        # 提交那一步也会走到这里：服务端其实已经提交、客户端却没等到确认（连接断了）。这时存档行已经在库里，
        # 指着这几个文件，不能删（PR #8 Opus 建议 1）。先按 settlement_id 查一次，查到的这一版用的文件留下；
        # 查不了（库连不上）就一个都不删：多几个孤儿文件只占空间，删错了是丢存档。
        keep = _keys_in_db(user_id, settlement_id)
        if keep is not None:
            storage.remove_files([k for k in stored if k not in keep])
        raise


def _keys_in_db(user_id: uuid.UUID, settlement_id: uuid.UUID) -> set[str] | None:
    """库里这个 id 的存档行用到的文件；没有这一行返回空集合，查询本身失败返回 None。"""
    try:
        with db.tx() as conn:
            row = conn.execute(
                sa.select(s_t.c.xlsx_keys, s_t.c.docx_key, s_t.c.zip_key, s_t.c.print_key).where(
                    s_t.c.user_id == user_id, s_t.c.id == settlement_id
                )
            ).first()
    except Exception:
        log.exception("生成失败后核对存档行失败，产物文件先不删")
        return None
    if row is None:
        return set()
    return {*row.xlsx_keys, row.docx_key, row.zip_key, row.print_key} - {None}


def _id_taken(settlement_id: uuid.UUID) -> bool:
    with db.tx() as conn:
        return conn.execute(sa.select(s_t.c.id).where(s_t.c.id == settlement_id)).first() is not None


def clean_remark(raw: str) -> str:
    return ledger.clean_text("remark", "本月备注", raw, REMARK_MAX, required=False)
