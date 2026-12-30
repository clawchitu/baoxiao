"""月度结算和历史存档的接口（plan.md PR10、PR11；design.md 第 6、10 节）。

- `GET  /api/settle/{YYYY-MM}/preview`：预览（行、补贴算式、单据张数、合计、拆表提示、车补汇总、能不能生成）。
- `POST /api/settle/{YYYY-MM}/generate {id, remark}`：生成一版存档。id 由客户端生成（同一个 id 重复提交返回
  已有那条，响应丢了再点不会多出一版）；同一个人同一个月同时只能有一次生成（advisory lock，第二个直接 409 busy）。
- `GET  /api/settle/{YYYY-MM}/office-label`：「办公费」那一列这个月的显示名（PR-Q：记一笔页、账本按月显示用）。
- `PUT  /api/settle/{YYYY-MM}/office-label {label}`：改这个月的显示名（PR-O；空 = 默认「办公费」）。
- `GET  /api/settle/{YYYY-MM}/versions`：这个月的全部版本（新的在前）和「有改动」标记。
- `GET  /api/settlements`：历史月份（每月最新一版）。
- `GET  /api/settlements/{id}`：一版存档的详情和能下的文件。
- `GET  /api/settlements/{id}/download?file=zip|xlsx|xlsx2…|docx|pdf`：下载原存档（字节不变，不重算）。
- `POST /api/settlements/{id}/link {file}`：24 小时免登录下载链接 `/d/<令牌>`，只能下这一个文件。
- `GET  /d/<令牌>`：免登录下载；错的、过期的、账号停用的一律给友好页面。

所有查询都带 user_id；别人的存档一律 404。
"""

from __future__ import annotations

import datetime as dt
import html
import re
import uuid
from urllib.parse import quote

import sqlalchemy as sa
from fastapi import APIRouter, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import distinct_on

from .. import car, clock, config, db, ledger, settlement, storage
from ..auth.sessions import Me
from ..auth.tokens import new_token, token_hash
from ..errors import ApiError, not_found
from ..schemas import Str

router = APIRouter()
s_t, dl = db.settlements, db.download_links

LINK_LIFETIME = dt.timedelta(hours=24)
FILE_RE = re.compile(settlement.LINK_FILES_RE)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


def _month(raw: str) -> str:
    return ledger.parse_month(raw, clock.today())


@router.get("/api/settle/{month}/preview")
def preview(month: str, user: Me) -> dict:
    m = _month(month)
    with db.tx() as conn:
        return settlement.preview_json(conn, user.id, m)


class OfficeLabelIn(BaseModel):
    label: Str(100) = ""


@router.get("/api/settle/{month}/office-label")
def get_office_label(month: str, user: Me) -> dict:
    m = _month(month)
    with db.tx() as conn:
        return {"month": m, "office_label": settlement.office_label(conn, user.id, m)}


@router.put("/api/settle/{month}/office-label")
def put_office_label(month: str, body: OfficeLabelIn, user: Me) -> dict:
    m = _month(month)
    label = settlement.clean_office_label(body.label)
    with db.tx() as conn:
        saved = settlement.set_office_label(conn, user.id, m, label)
    return {"month": m, "office_label": saved}


class GenerateIn(BaseModel):
    id: uuid.UUID
    remark: Str(500) = ""
    # 这个月有待补的记账时必须带 true（用户已确认先不算它们），否则 409 pending_entries
    include_pending_ack: bool = False
    # 「办公费」那一列的名字（PR-O）：带上时和生成在同一个事务里存下并用它生成；不带 = 用已存的
    office_label: Str(100) | None = None


@router.post("/api/settle/{month}/generate", status_code=201)
async def generate(month: str, body: GenerateIn, user: Me, response: Response) -> dict:
    m = _month(month)
    remark = settlement.clean_remark(body.remark)
    label = None if body.office_label is None else settlement.clean_office_label(body.office_label)
    row, created = await run_in_threadpool(
        settlement.generate, user.id, m, body.id, remark, pending_ack=body.include_pending_ack, office_label=label
    )
    if not created:
        response.status_code = 200
    return settlement.detail_json(row, changed=False if created else await run_in_threadpool(_changed, user.id, row))


def _changed(user_id: uuid.UUID, row) -> bool:
    with db.tx() as conn:
        return settlement.current_hash(conn, user_id, row.month) != row.data_hash


@router.get("/api/settle/{month}/versions")
def versions(month: str, user: Me) -> dict:
    m = _month(month)
    with db.tx() as conn:
        rows = conn.execute(
            sa.select(s_t).where(s_t.c.user_id == user.id, s_t.c.month == m).order_by(s_t.c.version.desc())
        ).all()
        current = settlement.current_hash(conn, user.id, m) if rows else None
        rate = car.plain(car.get_rate(conn))
    return {
        "month": m,
        "current_rate": rate,
        "versions": [settlement.brief_json(r, changed=r.data_hash != current) for r in rows],
    }


@router.get("/api/settlements")
def history(user: Me) -> dict:
    with db.tx() as conn:
        latest = conn.execute(
            sa.select(s_t)
            .where(s_t.c.user_id == user.id)
            .ext(distinct_on(s_t.c.month))
            .order_by(s_t.c.month.desc(), s_t.c.version.desc())
        ).all()
        counts = dict(
            conn.execute(
                sa.select(s_t.c.month, sa.func.count()).where(s_t.c.user_id == user.id).group_by(s_t.c.month)
            ).all()
        )
        months = [
            {
                "month": r.month,
                "version_count": counts.get(r.month, 0),
                "latest": settlement.brief_json(
                    r, changed=settlement.current_hash(conn, user.id, r.month) != r.data_hash
                ),
            }
            for r in latest
        ]
        rate = car.plain(car.get_rate(conn))
    # current_rate：「重新生成」前提示「将按现在的 X 元/公里计算」（L6-13）
    return {"months": months, "current_rate": rate}


def _get(conn: sa.Connection, user_id: uuid.UUID, sid: uuid.UUID):
    row = conn.execute(sa.select(s_t).where(s_t.c.user_id == user_id, s_t.c.id == sid)).first()
    if row is None:
        raise not_found()
    return row


@router.get("/api/settlements/{sid}")
def detail(sid: str, user: Me) -> dict:
    i = ledger.parse_id(sid)
    with db.tx() as conn:
        row = _get(conn, user.id, i)
        changed = settlement.current_hash(conn, user.id, row.month) != row.data_hash
    return settlement.detail_json(row, changed=changed)


# ---------------------------------------------------------------------------
# 下载


def _ascii_name(file: str, month: str) -> str:
    """不认 filename* 的老客户端用的 ASCII 名字。"""
    base = {"zip": "baoxiao", "docx": "chebu", "pdf": "fapiao"}.get(file, "baoxiaodan")
    suffix = file[4:] if file.startswith("xlsx") and len(file) > 4 else ""
    ext = "xlsx" if file.startswith("xlsx") else file
    return f"{base}_{month}{'_' + suffix if suffix else ''}.{ext}"


def content_disposition(name: str, ascii_name: str) -> str:
    """RFC 6266 + RFC 5987：`filename` 给 ASCII 兜底，`filename*=UTF-8''…` 给中文名。"""
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def _file_response(row, file: str) -> FileResponse:
    found = settlement.find_file(row, file)
    if found is None:
        raise ApiError(404, "no_such_file", "这一版没有这个文件")
    _, name, key = found
    try:
        path = storage.storage().get(key)
    except FileNotFoundError:
        raise ApiError(404, "file_missing", "文件不见了，请联系管理员") from None
    return FileResponse(
        path,
        media_type=settlement.media_of(file),
        headers={
            "Content-Disposition": content_disposition(name, _ascii_name(file, row.month)),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _file_param(file: str) -> str:
    if not FILE_RE.fullmatch(file or ""):
        raise ApiError(422, "invalid", "文件参数不对", fields=["file"])
    return file


@router.get("/api/settlements/{sid}/download")
def download(sid: str, user: Me, file: str = "zip") -> FileResponse:
    i = ledger.parse_id(sid)
    f = _file_param(file)
    with db.tx() as conn:
        row = _get(conn, user.id, i)
    return _file_response(row, f)


class LinkIn(BaseModel):
    file: Str(16) = "zip"


@router.post("/api/settlements/{sid}/link", status_code=201)
def create_link(sid: str, body: LinkIn, user: Me) -> dict:
    """24 小时免登录链接（微信里没有别的出路）。令牌 32 字节随机，库里只存 sha256；只能下这一个文件。"""
    i = ledger.parse_id(sid)
    f = _file_param(body.file)
    now = clock.now()
    token = new_token()
    with db.tx() as conn:
        row = _get(conn, user.id, i)
        found = settlement.find_file(row, f)
        if found is None:
            raise ApiError(404, "no_such_file", "这一版没有这个文件")
        # 顺手清掉这个人过期的链接
        conn.execute(sa.delete(dl).where(dl.c.user_id == user.id, dl.c.expires_at <= now))
        conn.execute(
            sa.insert(dl).values(
                id=uuid.uuid4(),
                token_hash=token_hash(token),
                user_id=user.id,
                settlement_id=row.id,
                file=f,
                expires_at=now + LINK_LIFETIME,
                created_at=now,
            )
        )
    return {
        "url": f"{config.public_origin()}/d/{token}",
        "file": f,
        "name": found[1],
        "expires_at": (now + LINK_LIFETIME).isoformat(),
    }


EXPIRED_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>链接已过期</title>
<style>
body{{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f6f7f9;color:#111827}}
.c{{max-width:420px;margin:18vh auto 0;padding:28px 22px;background:#fff;
border:1px solid #e5e7eb;border-radius:14px;text-align:center}}
h1{{font-size:21px;margin:0 0 10px}}p{{font-size:16px;line-height:1.6;color:#4b5563;margin:0 0 18px}}
a{{display:inline-block;padding:12px 22px;border-radius:10px;background:#0f7b64;color:#fff;
text-decoration:none;font-weight:600}}
</style></head><body><div class="c"><h1>{title}</h1><p>{message}</p><a href="/">打开报销小助手</a></div></body></html>
"""


def _expired_page() -> HTMLResponse:
    page = EXPIRED_PAGE.format(title="链接已过期", message=html.escape("链接已过期，请回到小助手重新生成。"))
    return HTMLResponse(page, status_code=404, headers={"Cache-Control": "no-store"})


@router.get("/d/{token}", include_in_schema=False)
def public_download(token: str):
    """免登录下载：只认令牌绑定的那一个文件（不看查询参数），过期、错的、账号停用的一律给同一个友好页面。"""
    if not TOKEN_RE.fullmatch(token):
        return _expired_page()
    u = db.users
    with db.tx() as conn:
        hit = conn.execute(
            sa.select(dl.c.file, s_t)
            .select_from(dl.join(s_t, sa.and_(s_t.c.user_id == dl.c.user_id, s_t.c.id == dl.c.settlement_id)))
            .join(u, u.c.id == dl.c.user_id)
            .where(dl.c.token_hash == token_hash(token), dl.c.expires_at > clock.now(), u.c.status == "active")
        ).first()
    if hit is None:
        return _expired_page()
    try:
        return _file_response(hit, hit.file)
    except ApiError:
        return _expired_page()
