"""附件：上传到某笔记账（导航截图挂车补）、切换发票 / 其他凭证、删除、带鉴权查看。

plan.md PR8、O7、L4、L6-10、L6-11；design.md 第 7 节。

上传（REVIEW.md 12.3 第 5 条、第 8 条）：
- 请求体就是文件本身（不走 multipart），边收边写进 FILES_DIR/tmp 的临时文件，同时算 sha256，不整个读进内存；
- 单个上限 15 MB：Content-Length 超了直接 413，没带长度的边收边数，超了也 413；
- 类型只按文件头判断（JPEG、PNG、WebP、PDF），扩展名和 Content-Type 都不信；OFD（全电发票，只挂记账）是 ZIP 包：
  文件头是 ZIP、文件名是 .ofd 或声明 application/ofd、包里有 OFD.xml 才收（没有 OFD.xml 的 ZIP 一律拒）；
- 存储位置由服务端生成（u/<user_id>/<yyyy>/<mm>/<uuid>.<ext>），不由文件名拼出；
- 先落盘再写库；写库失败就删掉刚落盘的文件。附件 id 由客户端生成：同一个 id 重传返回已有的那条，不会多一张。
- PDF / OFD 顺手读出发票号码存进 invoice_no（读不出是 NULL），查重复报销用。

一笔挂多张发票（PR-N，黄总 12/1）：按附件汇总的记账（amount_mode=attachments），每张附件带自己的类别和金额
（上传时的查询参数 category / amount / amount_source，或 PATCH），上传、改、删都在同一个事务里先锁记账、
改附件、再重算记账的四项金额（ledger.recompute_amounts）。发票没金额 = 整笔待补；凭证没金额不计入。
同一笔里同号的发票不让传第二张（409 duplicate_invoice）。删过的附件 id 记取消标记（entry_tombstones），
删除先到、上传后到时不会把用户已去掉的那张传上来、计进金额（409 cancelled）。
要传的附件先登记（plan，status=uploading，保存记账时同一个事务、或改一笔时开始传之前），文件传上来才变 stored；
登记过的那一行上传时只填文件，类型、类别、金额只由登记和 PATCH 定。有 uploading 行的记账是待补「附件没传完」。

电子发票识别 `POST /api/invoices/parse`（PR-G）：请求体同上传（同样的上限和类型判断），只收 PDF / OFD，
读出号码、日期、价税合计、类别（app/invoice.py），PDF 还用二维码核对；文件不留。号码和自己已传过的发票重了
返回 duplicate（只查自己的）。`exclude` 是这张文件自己的附件 id（编辑时选了就传，别把自己当成重复）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert
from starlette.requests import ClientDisconnect

from .. import clock, db, invoice, ledger, storage
from ..auth.sessions import Me
from ..errors import ApiError, not_found
from ..schemas import Str
from ..storage.sniff import HEAD_BYTES, OFD, ZIP_MAGIC, sniff

router = APIRouter()
a, e, ct = db.attachments, db.entries, db.car_trips
tomb = db.entry_tombstones
NO_AMOUNT = {"category": None, "amount": None, "amount_source": None}
FILE_FIELDS = ("mime", "size", "sha256", "storage_key", "invoice_no")

MAX_SIZE = 15 * 1024 * 1024
NAME_MAX = 100
EXT_OF_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "application/ofd": "ofd",
}


def too_large() -> ApiError:
    return ApiError(413, "too_large", "文件太大了，单个不能超过 15 MB")


def bad_type() -> ApiError:
    return ApiError(415, "bad_type", "只能传 JPEG、PNG、WebP 图片或 PDF、OFD")


def _clean_name(raw: str) -> str:
    """原文件名只用来显示和下载时的建议文件名：去掉路径、控制字符，限长。"""
    name = re.split(r"[\\/]", raw or "")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:NAME_MAX]


def _owner_of(row, owner: str) -> uuid.UUID | None:
    return row.entry_id if owner == "entry" else row.car_trip_id


def keeps_amounts(entry) -> bool:
    """这笔记账的附件记不记类别和金额：过路费（带 car_trip_id）不记；别的都记。
    手填模式（「自动计算」关着，PR-P）的也照记：只是不按票汇总，切回自动时按这些重算（黄总 12/5）。"""
    return entry.car_trip_id is None


def _amount_fields(priced: bool, category: str | None, amount: str | None, amount_source: str | None) -> dict:
    """附件的类别、金额、来源。过路费记账和车补的导航截图一律不记（NULL）。
    金额空或 0 = 没有金额；有金额必须有类别；来源只认 parsed（识别值原样），其余一律算 manual。"""
    if not priced:
        return dict(NO_AMOUNT)
    if category is not None and category not in ledger.AMOUNT_FIELDS:
        raise ApiError(422, "invalid", "类别不对", fields=["category"])
    v = ledger.parse_amount("amount", amount or "", "金额")
    if v == 0:
        return {"category": category, "amount": None, "amount_source": None}
    if category is None:
        raise ApiError(422, "invalid", "请选类别", fields=["category"])
    return {"category": category, "amount": v, "amount_source": "parsed" if amount_source == "parsed" else "manual"}


def _lock_att(conn: sa.Connection, user_id: uuid.UUID, att_id: uuid.UUID) -> None:
    """同一个附件 id 的上传入库和删除排队（事务级 advisory lock）：删除先到、上传后到也不会交错。
    加锁顺序：它总在锁记账之前拿，不会和「记账 → 附件」成环。"""
    d = hashlib.sha256(f"att:{user_id}:{att_id}".encode()).digest()
    conn.execute(sa.select(sa.func.pg_advisory_xact_lock(int.from_bytes(d[:8], "big", signed=True))))


def _cancelled(conn: sa.Connection, user_id: uuid.UUID, att_id: uuid.UUID) -> None:
    if conn.execute(sa.select(tomb.c.id).where(tomb.c.user_id == user_id, tomb.c.id == att_id)).first() is not None:
        raise ApiError(409, "cancelled", "这张已经删掉了，请重新选择文件")


def _lock_parent(conn: sa.Connection, user_id: uuid.UUID, owner: str, owner_id: uuid.UUID):
    """记账（FOR UPDATE：附件变动和重算金额都在它后面排队）或车补（只查在不在）；不是自己的、不在都 404。"""
    if owner == "entry":
        q = sa.select(e).where(e.c.user_id == user_id, e.c.id == owner_id).with_for_update()
    else:
        q = sa.select(ct.c.id).where(ct.c.user_id == user_id, ct.c.id == owner_id)
    row = conn.execute(q).first()
    if row is None:
        raise not_found()
    return row


def _take_existing(existing, owner: str, owner_id: uuid.UUID):
    """同一个附件 id 重传（上次其实存上了、只是没收到响应；或两次上传同时到）：挂的记账（或车补）必须一样，
    其余照存着的那份返回，不改（PR-N Codex 第 1 轮必须修 2）。迟到的上传带的是旧的类型、类别、金额，
    用户之后用 PATCH 改过的不能被它盖掉；客户端拿到返回的那条再和自己最后选的比，
    不一样才 PATCH（uploadQueue.ensureFields）。"""
    if _owner_of(existing, owner) != owner_id:
        raise ApiError(409, "id_conflict", "附件编号冲突，请重新选择文件")
    return existing


def _precheck(
    user_id: uuid.UUID, owner: str, owner_id: uuid.UUID, att_id: uuid.UUID, raw: tuple
) -> tuple[dict | None, dict]:
    """收文件之前：记账 / 车补必须是自己的（否则 404），金额参数要对（否则 422），这个 id 没删过（否则 409）。
    同一个附件 id 已经传过就直接返回那条（不再收文件，也不改它）。返回 (已有那条, 附件的金额字段)。"""
    with db.tx() as conn:
        parent = _lock_parent(conn, user_id, owner, owner_id)
        fields = _amount_fields(owner == "entry" and keeps_amounts(parent), *raw)
        # 判重按 (user_id, id)：别人的附件 id 在这里查不到，落到写库时的主键冲突上返回 409
        existing = conn.execute(sa.select(a).where(a.c.user_id == user_id, a.c.id == att_id).with_for_update()).first()
        if existing is None:
            _cancelled(conn, user_id, att_id)
            return None, fields
        if existing.status == "uploading":
            # 保存记账时登记过的：收文件，填到那一行上（类别、金额照登记 / PATCH 过的，不看这次请求带的）
            if _owner_of(existing, owner) != owner_id:
                raise ApiError(409, "id_conflict", "附件编号冲突，请重新选择文件")
            return None, fields
        row = _take_existing(existing, owner, owner_id)
        if owner == "entry":
            ledger.recompute_amounts(conn, user_id, owner_id)
        return ledger.attachment_json(row), fields


# ---------------------------------------------------------------------------
# 登记要传的附件（PR-N Codex 第 2 轮）：保存记账时（或改一笔时选了新文件、开始传之前）先把每张登记成 uploading 行，
# 类别和金额就在行上。有 uploading 行的记账是待补「附件没传完」（entries.uploading_count 由 recompute_amounts
# 按行重算），文件传上来那一行才变 stored。没有可被覆盖的计数：几个标签页、几批文件各自是自己的行。


class Planned(BaseModel):
    id: uuid.UUID
    kind: Literal["invoice", "other"] = "invoice"
    orig_name: Str(300) = ""
    category: Str(32) | None = None
    amount: Str(32) | None = None
    amount_source: Str(16) | None = None


PLAN_MAX = 50


def lock_planned(conn: sa.Connection, user_id: uuid.UUID, ids) -> None:
    """登记 / 放弃附件之前先拿这些附件 id 的锁（按 id 排序），再锁记账：和上传、删附件一样「附件锁 → 记账」，不成环。"""
    for att_id in sorted(set(ids)):
        _lock_att(conn, user_id, att_id)


def plan(conn: sa.Connection, user_id: uuid.UUID, entry, items: list[Planned]) -> None:
    """把要传的附件登记到这笔记账上（调用方已按 lock_planned → 锁记账的顺序拿好锁）。
    已经有这个 id（重试、上次登记过）：同一笔就什么都不做，挂在别处 409；删过的 id 跳过（上传时会 409 cancelled）。"""
    if len(items) > PLAN_MAX:
        raise ApiError(422, "invalid", f"一次最多 {PLAN_MAX} 张", fields=["planned_attachments"])
    now = clock.now()
    for i, it in enumerate(items):
        if conn.execute(sa.select(tomb.c.id).where(tomb.c.user_id == user_id, tomb.c.id == it.id)).first():
            continue
        fields = _amount_fields(keeps_amounts(entry), it.category, it.amount, it.amount_source)
        row = conn.execute(
            insert(a)
            .values(
                id=it.id,
                user_id=user_id,
                entry_id=entry.id,
                kind=it.kind,
                orig_name=_clean_name(it.orig_name),
                status="uploading",
                # 一次登记的几张按选的先后排（附件编号、报销包里的顺序跟着建立时间走）
                created_at=now + dt.timedelta(microseconds=i),
                **fields,
            )
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(a.c.id)
        ).first()
        if row is None:
            mine = conn.execute(sa.select(a.c.entry_id).where(a.c.user_id == user_id, a.c.id == it.id)).first()
            if mine is None or mine.entry_id != entry.id:
                raise ApiError(409, "id_conflict", "附件编号冲突，请重新选择文件")
    ledger.recompute_amounts(conn, user_id, entry.id)


def abandon(conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID, ids: list[uuid.UUID] | None) -> list[str]:
    """「先不传了」：去掉这笔记账上的这些附件（ids 为 None = 所有还没传完的），记取消标记、重算，一个事务。
    给了 ids 时不管传没传上都去掉（没收到响应的那张其实存上了，用户说不要就不要）。返回要删的文件。
    调用方已拿好附件锁和记账锁。"""
    where = [a.c.user_id == user_id, a.c.entry_id == entry_id]
    where.append(a.c.status == "uploading" if ids is None else a.c.id.in_(ids))
    gone = conn.execute(sa.delete(a).where(*where).returning(a.c.id, a.c.storage_key)).all()
    now = clock.now()
    for att_id in {*(x.id for x in gone), *(ids or [])}:
        conn.execute(insert(tomb).values(user_id=user_id, id=att_id, created_at=now).on_conflict_do_nothing())
    ledger.recompute_amounts(conn, user_id, entry_id)
    return [x.storage_key for x in gone if x.storage_key]


WRITE_BATCH = 1024 * 1024


def _write(f, data: bytes) -> None:
    f.write(data)


def _sync_close(f) -> None:
    try:
        f.flush()
        os.fsync(f.fileno())
    finally:
        f.close()


async def _receive(request: Request, dst: Path) -> tuple[int, str, bytes]:
    """把请求体流式写进 dst，返回 (字节数, sha256, 文件头)。超过上限抛 413。

    内存里最多攒 1 MB 就写一次盘；写盘和 fsync 放到线程池里（生产只有 1 个 worker，不能让事件循环等磁盘）。"""
    size = 0
    digest = hashlib.sha256()
    head = b""
    buf = bytearray()
    f = await run_in_threadpool(open, dst, "wb")
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_SIZE:
                raise too_large()
            if len(head) < HEAD_BYTES:
                head += chunk[: HEAD_BYTES - len(head)]
            digest.update(chunk)
            buf += chunk
            if len(buf) >= WRITE_BATCH:
                await run_in_threadpool(_write, f, bytes(buf))
                buf.clear()
        if buf:
            await run_in_threadpool(_write, f, bytes(buf))
    finally:
        await run_in_threadpool(_sync_close, f)
    return size, digest.hexdigest(), head


def _insert(values: dict) -> tuple[sa.Row | None, bool]:
    owner = "entry" if values.get("entry_id") is not None else "car_trip"
    owner_id = values[f"{owner}_id"]
    user_id = values["user_id"]
    try:
        with db.tx() as conn:
            _lock_att(conn, user_id, values["id"])
            _lock_parent(conn, user_id, owner, owner_id)
            mine = conn.execute(
                sa.select(a).where(a.c.user_id == user_id, a.c.id == values["id"]).with_for_update()
            ).first()
            if mine is not None and mine.status == "uploading":
                # 登记过的那一行：只填文件，类型、类别、金额、文件名、建立时间都不动（它们只由登记和 PATCH 定）
                if _owner_of(mine, owner) != owner_id:
                    return None, False
                if values["invoice_no"]:
                    _no_duplicate_in_entry(conn, user_id, owner_id, values["invoice_no"], values["id"])
                row = conn.execute(
                    sa.update(a)
                    .where(a.c.user_id == user_id, a.c.id == values["id"])
                    .values(status="stored", **{k: values[k] for k in FILE_FIELDS})
                    .returning(a)
                ).one()
                ledger.recompute_amounts(conn, user_id, owner_id)
                return row, True
            if mine is None:
                _cancelled(conn, user_id, values["id"])
                if owner == "entry" and values["invoice_no"]:
                    _no_duplicate_in_entry(conn, user_id, owner_id, values["invoice_no"], values["id"])
                row = conn.execute(
                    insert(a).values(**values).on_conflict_do_nothing(index_elements=["id"]).returning(a)
                ).first()
                if row is None:
                    # 主键被别人的附件占着：由调用方报 409
                    return None, False
                created = True
            else:
                # 同一个 id 的两次上传同时到了：留先到的那份，不改
                row, created = _take_existing(mine, owner, owner_id), False
            if owner == "entry":
                ledger.recompute_amounts(conn, user_id, owner_id)
            return row, created
    except sa.exc.IntegrityError:
        # 收文件期间这笔记账 / 这条车补被删了（组合外键挂不上）
        raise not_found() from None


def _no_duplicate_in_entry(
    conn: sa.Connection, user_id: uuid.UUID, entry_id: uuid.UUID, invoice_no: str, att_id: uuid.UUID
) -> None:
    """同一笔里已经有同号的发票：不让传第二张（跨记账的重复只提示，见 /api/invoices/parse 的 duplicate）。"""
    q = sa.select(a.c.id).where(
        a.c.user_id == user_id, a.c.entry_id == entry_id, a.c.invoice_no == invoice_no, a.c.id != att_id
    )
    if conn.execute(q.limit(1)).first() is not None:
        raise ApiError(409, "duplicate_invoice", "这张发票这一笔里已经有了，不用再传")


@router.post("/api/entries/{entry_id}/attachments", status_code=201)
async def upload(
    entry_id: str,
    request: Request,
    response: Response,
    user: Me,
    id: str,  # noqa: A002 —— 客户端生成的附件 id
    kind: Literal["invoice", "other"] = "invoice",
    name: str = "",
    category: str | None = None,
    amount: str | None = None,
    amount_source: str | None = None,
) -> dict:
    """记账的发票 / 其他凭证（车补的过路费记账也一样能加，L4）。category / amount / amount_source：这张计入哪一列、
    多少钱（按附件汇总的记账才记，见 _amount_fields）。"""
    raw = (category, amount, amount_source)
    return await _upload("entry", ledger.parse_id(entry_id), request, response, user, id, kind, name, raw)


@router.post("/api/car-trips/{car_id}/attachments", status_code=201)
async def upload_nav(
    car_id: str,
    request: Request,
    response: Response,
    user: Me,
    id: str,  # noqa: A002 —— 客户端生成的附件 id
    name: str = "",
) -> dict:
    """车补的导航截图（kind 固定 nav，不计单据张数）。"""
    return await _upload("car_trip", ledger.parse_id(car_id), request, response, user, id, "nav", name)


async def _detect(request: Request, head: bytes, tmp: Path, name: str, *, ofd_ok: bool) -> tuple[str, str]:
    """(mime, 扩展名)；认不出抛 415。OFD 只挂记账（导航截图不收）。"""
    detected = sniff(head)
    if (
        detected is None
        and ofd_ok
        and head.startswith(ZIP_MAGIC)
        and (name.lower().endswith(".ofd") or request.headers.get("content-type", "").startswith("application/ofd"))
        and await run_in_threadpool(invoice.is_ofd_limited, tmp)
    ):
        detected = OFD
    if detected is None:
        raise bad_type()
    return detected


@router.post("/api/invoices/parse")
async def parse_invoice(request: Request, user: Me, name: str = "", exclude: str | None = None) -> dict:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_SIZE:
        raise too_large()
    tmp = storage.storage().temp_path()
    try:
        try:
            size, _, head = await _receive(request, tmp)
        except ClientDisconnect:
            raise ApiError(400, "disconnected", "上传中断了，请重试") from None
        if size == 0:
            raise ApiError(400, "empty", "文件是空的")
        _, ext = await _detect(request, head, tmp, name, ofd_ok=True)
        if ext not in ("pdf", "ofd"):
            raise ApiError(415, "bad_type", "只能识别 PDF、OFD 电子发票")
        parsed = await run_in_threadpool(invoice.parse_file, tmp, ext, tmp.parent)
    finally:
        tmp.unlink(missing_ok=True)
    dup = await run_in_threadpool(_duplicate, user.id, parsed.invoice_no, exclude) if parsed.invoice_no else None
    return {**parsed.json(), "duplicate": dup}


def _duplicate(user_id: uuid.UUID, invoice_no: str, exclude: str | None) -> dict | None:
    """自己已传过同一个发票号码的发票：最早那张挂的记账。"""
    t = db.trips
    q = (
        sa.select(e.c.id, e.c.date, e.c.client, t.c.region)
        .select_from(
            a.join(e, sa.and_(e.c.user_id == a.c.user_id, e.c.id == a.c.entry_id)).outerjoin(
                t, sa.and_(t.c.user_id == e.c.user_id, t.c.id == e.c.trip_id)
            )
        )
        .where(a.c.user_id == user_id, a.c.invoice_no == invoice_no)
        .order_by(a.c.created_at, a.c.id)
        .limit(1)
    )
    try:
        if exclude:
            q = q.where(a.c.id != uuid.UUID(exclude))
    except ValueError:
        pass
    with db.tx() as conn:
        row = conn.execute(q).first()
    if row is None:
        return None
    return {"entry_id": str(row.id), "date": row.date.isoformat(), "client": row.client, "region": row.region}


async def _upload(
    owner: str,
    owner_id: uuid.UUID,
    request: Request,
    response: Response,
    user,
    raw_id: str,
    kind: str,
    name: str,
    raw: tuple = (None, None, None),
) -> dict:
    try:
        att_id = uuid.UUID(raw_id)
    except ValueError:
        raise ApiError(422, "invalid", "附件编号不对", fields=["id"]) from None
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_SIZE:
        raise too_large()
    if any(x is not None and "\x00" in x for x in raw):
        raise ApiError(422, "invalid", "填写的内容不对")
    existing, fields = await run_in_threadpool(_precheck, user.id, owner, owner_id, att_id, raw)
    if existing is not None:
        response.status_code = 200
        return existing

    st = storage.storage()
    tmp = st.temp_path()
    key = None
    try:
        try:
            size, sha256, head = await _receive(request, tmp)
        except ClientDisconnect:
            raise ApiError(400, "disconnected", "上传中断了，请重试") from None
        if size == 0:
            raise ApiError(400, "empty", "文件是空的")
        mime, ext = await _detect(request, head, tmp, name, ofd_ok=owner == "entry")
        invoice_no = None
        if ext in ("pdf", "ofd"):
            parsed = await run_in_threadpool(invoice.parse_file, tmp, ext, tmp.parent, with_qr=False, wait=False)
            invoice_no = parsed.invoice_no
        key = storage.new_key(user.id, clock.now(), ext)
        await run_in_threadpool(st.put, key, tmp)
    finally:
        tmp.unlink(missing_ok=True)

    values = {
        "id": att_id,
        "user_id": user.id,
        f"{owner}_id": owner_id,
        "kind": kind,
        "orig_name": _clean_name(name),
        "mime": mime,
        "size": size,
        "sha256": sha256,
        "storage_key": key,
        "created_at": clock.now(),
        "invoice_no": invoice_no,
        **fields,
    }
    try:
        row, created = await run_in_threadpool(_insert, values)
    except BaseException:
        st.delete(key)
        raise
    if not created:
        # 同一个附件 id 的两次上传同时到了：留先到的那份，删掉这份
        st.delete(key)
        if row is None or _owner_of(row, owner) != owner_id:
            raise ApiError(409, "id_conflict", "附件编号冲突，请重新选择文件")
        response.status_code = 200
    return ledger.attachment_json(row)


def _get(conn: sa.Connection, user_id: uuid.UUID, att_id: uuid.UUID, *, lock: bool = False):
    q = sa.select(a).where(a.c.user_id == user_id, a.c.id == att_id)
    if lock:
        q = q.with_for_update()
    row = conn.execute(q).first()
    if row is None:
        raise not_found()
    return row


class AttachmentPatch(BaseModel):
    """都可不带；带了才改。amount 传 "" 是清空（发票清空 = 待补）。"""

    kind: Literal["invoice", "other"] | None = None
    category: Literal["amt_transport", "amt_lodging", "amt_entertain", "amt_office"] | None = None
    amount: Str(32) | None = None
    amount_source: Literal["parsed", "manual"] | None = None


def _lock_entry_of(conn: sa.Connection, user_id: uuid.UUID, aid: uuid.UUID):
    """附件所在的记账先上锁（加锁顺序 entries → attachments），再锁附件。返回 (记账, 附件)；导航截图记账是 None。"""
    entry_id = _get(conn, user_id, aid).entry_id
    entry = _lock_parent(conn, user_id, "entry", entry_id) if entry_id is not None else None
    return entry, _get(conn, user_id, aid, lock=True)


@router.patch("/api/attachments/{att_id}")
def patch_attachment(att_id: str, body: AttachmentPatch, user: Me) -> dict:
    """发票 ⇄ 其他凭证（design.md 第 8 节第 14 条）、类别、金额（PR-N）。导航截图（挂车补的）不能改。
    改完重算这笔的金额。"""
    aid = ledger.parse_id(att_id)
    given = body.model_fields_set
    with db.tx() as conn:
        entry, row = _lock_entry_of(conn, user.id, aid)
        if entry is None:
            raise ApiError(409, "not_entry_attachment", "导航截图不能改成发票或凭证")
        values: dict = {}
        if "kind" in given and body.kind is not None:
            values["kind"] = body.kind
        if given & {"category", "amount", "amount_source"}:
            if not keeps_amounts(entry):
                raise ApiError(409, "manual_entry", "这笔是车补的过路费，附件不单独记金额")
            category = body.category if "category" in given else row.category
            if "amount" in given:
                amount = body.amount or ""
                source = body.amount_source
            else:
                amount = ledger.money_str(row.amount) if row.amount is not None else ""
                source = body.amount_source if "amount_source" in given else row.amount_source
            values.update(_amount_fields(True, category, amount, source))
        if values:
            row = conn.execute(
                sa.update(a).where(a.c.user_id == user.id, a.c.id == aid).values(**values).returning(a)
            ).one()
            ledger.recompute_amounts(conn, user.id, entry.id)
    return ledger.attachment_json(row)


@router.delete("/api/attachments/{att_id}", status_code=204)
def delete_attachment(att_id: str, user: Me) -> None:
    """删一张附件，重算这笔的金额。不管这张在不在，都记下取消标记 (user_id, 附件 id)：没传上的那张去掉时，
    删除可能先到、上传后到，有了标记那次上传就入不了库，不会把用户去掉的票计进金额。这张不在照旧 404。"""
    aid = ledger.parse_id(att_id)
    row = None
    with db.tx() as conn:
        _lock_att(conn, user.id, aid)
        conn.execute(insert(tomb).values(user_id=user.id, id=aid, created_at=clock.now()).on_conflict_do_nothing())
        try:
            entry, row = _lock_entry_of(conn, user.id, aid)
        except ApiError:
            entry = None
        if row is not None:
            conn.execute(sa.delete(a).where(a.c.user_id == user.id, a.c.id == aid))
            if entry is not None:
                ledger.recompute_amounts(conn, user.id, entry.id)
    if row is None:
        raise not_found()
    storage.remove_files([row.storage_key])


@router.get("/api/attachments/{att_id}/file")
def view_file(att_id: str, user: Me) -> FileResponse:
    """带鉴权查看：Content-Type 用上传时按文件头认出的类型，inline（PDF 也在浏览器里打开），nosniff。"""
    aid = ledger.parse_id(att_id)
    with db.tx() as conn:
        row = _get(conn, user.id, aid)
    if row.status != "stored":
        raise ApiError(404, "file_missing", "这张还没传完")
    try:
        path = storage.storage().get(row.storage_key)
    except FileNotFoundError:
        raise ApiError(404, "file_missing", "文件不见了") from None
    ext = EXT_OF_MIME[row.mime]
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", row.orig_name) or "附件"
    # OFD 浏览器打不开，直接下载
    how = "attachment" if ext == "ofd" else "inline"
    disposition = f"{how}; filename=\"attachment.{ext}\"; filename*=UTF-8''{quote(f'{base}.{ext}', safe='')}"
    return FileResponse(
        path,
        media_type=row.mime,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )
