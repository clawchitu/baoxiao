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

电子发票识别 `POST /api/invoices/parse`（PR-G）：请求体同上传（同样的上限和类型判断），只收 PDF / OFD，
读出号码、日期、价税合计、类别（app/invoice.py），PDF 还用二维码核对；文件不留。号码和自己已传过的发票重了
返回 duplicate（只查自己的）。`exclude` 是这张文件自己的附件 id（编辑时选了就传，别把自己当成重复）。
"""

from __future__ import annotations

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
from ..storage.sniff import HEAD_BYTES, OFD, ZIP_MAGIC, sniff

router = APIRouter()
a, e, ct = db.attachments, db.entries, db.car_trips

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


def _take_existing(conn: sa.Connection, existing, owner: str, owner_id: uuid.UUID, kind: str):
    """同一个附件 id 重传（上次其实存上了、只是没收到响应）：挂的记账（或车补）必须一样；类型以这次请求为准
    （用户可能在「没传上」的缩略图上把发票切成了凭证，不能悄悄留着旧类型）。"""
    if _owner_of(existing, owner) != owner_id:
        raise ApiError(409, "id_conflict", "附件编号冲突，请重新选择文件")
    if existing.kind != kind:
        existing = conn.execute(
            sa.update(a).where(a.c.user_id == existing.user_id, a.c.id == existing.id).values(kind=kind).returning(a)
        ).one()
    return existing


def _precheck(user_id: uuid.UUID, owner: str, owner_id: uuid.UUID, att_id: uuid.UUID, kind: str) -> dict | None:
    """记账 / 车补必须是自己的（否则 404）；同一个附件 id 已经传过就直接返回那条（不再收文件，类型按这次的）。"""
    parent = e if owner == "entry" else ct
    with db.tx() as conn:
        if (
            conn.execute(sa.select(parent.c.id).where(parent.c.user_id == user_id, parent.c.id == owner_id)).first()
            is None
        ):
            raise not_found()
        # 判重按 (user_id, id)：别人的附件 id 在这里查不到，落到写库时的主键冲突上返回 409
        existing = conn.execute(sa.select(a).where(a.c.user_id == user_id, a.c.id == att_id).with_for_update()).first()
        if existing is None:
            return None
        return ledger.attachment_json(_take_existing(conn, existing, owner, owner_id, kind))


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
    try:
        with db.tx() as conn:
            row = conn.execute(
                insert(a).values(**values).on_conflict_do_nothing(index_elements=["id"]).returning(a)
            ).first()
            if row is not None:
                return row, True
            # 主键已被占：只认自己的（并发的同一次重传）；别人的返回 None，由调用方报 409
            mine = conn.execute(
                sa.select(a).where(a.c.user_id == values["user_id"], a.c.id == values["id"]).with_for_update()
            ).first()
            owner_id = values[f"{owner}_id"]
            if mine is not None and _owner_of(mine, owner) == owner_id:
                mine = _take_existing(conn, mine, owner, owner_id, values["kind"])
            return mine, False
    except sa.exc.IntegrityError:
        # 收文件期间这笔记账 / 这条车补被删了（组合外键挂不上）
        raise not_found() from None


@router.post("/api/entries/{entry_id}/attachments", status_code=201)
async def upload(
    entry_id: str,
    request: Request,
    response: Response,
    user: Me,
    id: str,  # noqa: A002 —— 客户端生成的附件 id
    kind: Literal["invoice", "other"] = "invoice",
    name: str = "",
) -> dict:
    """记账的发票 / 其他凭证（车补的过路费记账也一样能加，L4）。"""
    return await _upload("entry", ledger.parse_id(entry_id), request, response, user, id, kind, name)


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
    owner: str, owner_id: uuid.UUID, request: Request, response: Response, user, raw_id: str, kind: str, name: str
) -> dict:
    try:
        att_id = uuid.UUID(raw_id)
    except ValueError:
        raise ApiError(422, "invalid", "附件编号不对", fields=["id"]) from None
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_SIZE:
        raise too_large()
    existing = await run_in_threadpool(_precheck, user.id, owner, owner_id, att_id, kind)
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


class KindIn(BaseModel):
    kind: Literal["invoice", "other"]


@router.patch("/api/attachments/{att_id}")
def set_kind(att_id: str, body: KindIn, user: Me) -> dict:
    """发票 ⇄ 其他凭证（design.md 第 8 节第 14 条）。导航截图（挂车补的）不能切。"""
    aid = ledger.parse_id(att_id)
    with db.tx() as conn:
        row = _get(conn, user.id, aid, lock=True)
        if row.entry_id is None:
            raise ApiError(409, "not_entry_attachment", "导航截图不能改成发票或凭证")
        row = conn.execute(
            sa.update(a).where(a.c.user_id == user.id, a.c.id == aid).values(kind=body.kind).returning(a)
        ).one()
    return ledger.attachment_json(row)


@router.delete("/api/attachments/{att_id}", status_code=204)
def delete_attachment(att_id: str, user: Me) -> None:
    aid = ledger.parse_id(att_id)
    with db.tx() as conn:
        row = _get(conn, user.id, aid, lock=True)
        conn.execute(sa.delete(a).where(a.c.user_id == user.id, a.c.id == aid))
    storage.remove_files([row.storage_key])


@router.get("/api/attachments/{att_id}/file")
def view_file(att_id: str, user: Me) -> FileResponse:
    """带鉴权查看：Content-Type 用上传时按文件头认出的类型，inline（PDF 也在浏览器里打开），nosniff。"""
    aid = ledger.parse_id(att_id)
    with db.tx() as conn:
        row = _get(conn, user.id, aid)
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
