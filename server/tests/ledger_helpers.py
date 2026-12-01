"""记账测试的小工具：建行程、记一笔、传附件、记车补（接口或直接往库里插）。"""

from __future__ import annotations

import datetime as dt
import io
import uuid
import zipfile

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import clock, db

# 最小的合法文件头（类型只按文件头认）
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64


def _zip(**files: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, data in files.items():
            zf.writestr(n.replace("__", "/"), data)
    return buf.getvalue()


# OFD（全电发票）是 ZIP 包，根目录有 OFD.xml
OFD = _zip(**{"OFD.xml": b"<ofd:OFD/>", "Doc_0__Document.xml": b"<ofd:Document/>"})
NOT_OFD_ZIP = _zip(**{"readme.txt": b"hi"})
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def new_trip(c: TestClient, region="南京江宁", start="2026-11-10", end: str | None = "2026-11-13") -> dict:
    body = {"id": str(uuid.uuid4()), "region": region, "start_date": start}
    if end is not None:
        body["end_date"] = end
    r = c.post("/api/trips", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def trip_entry(c: TestClient, trip_id: str, date="2026-11-11", **amounts) -> dict:
    body = {"id": str(uuid.uuid4()), "mode": "trip", "trip_id": trip_id, "date": date, **amounts}
    if not any(k.startswith("amt_") for k in amounts):
        body["amt_transport"] = "100.00"
    r = c.post("/api/entries", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def local_entry(c: TestClient, client="无锡测试公司", date="2026-11-05", **amounts) -> dict:
    body = {"id": str(uuid.uuid4()), "mode": "local", "client": client, "date": date, **amounts}
    if not any(k.startswith("amt_") for k in amounts):
        body["amt_entertain"] = "50.00"
    r = c.post("/api/entries", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def upload(c: TestClient, entry_id: str, data: bytes = JPEG, kind="invoice", name="发票.jpg", att_id=None, **kw):
    params = {"id": att_id or str(uuid.uuid4()), "kind": kind, "name": name}
    headers = {"Content-Type": kw.pop("content_type", "image/jpeg")}
    return c.post(f"/api/entries/{entry_id}/attachments", params=params, content=data, headers=headers, **kw)


def uploaded(c: TestClient, entry_id: str, data: bytes = JPEG, kind="invoice", **kw) -> dict:
    r = upload(c, entry_id, data, kind, **kw)
    assert r.status_code == 201, r.text
    return r.json()


def car_body(**kw) -> dict:
    body = {
        "start_date": "2026-11-24",
        "end_date": "2026-11-25",
        "origin": "无锡",
        "destination": "上海",
        "km": "279",
        "work_content": "拜访客户",
        "toll_amount": "",
    }
    body.update(kw)
    return body


def new_car_trip(c: TestClient, **kw) -> dict:
    body = car_body(**kw)
    body.setdefault("id", str(uuid.uuid4()))
    r = c.post("/api/car-trips", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def upload_nav(c: TestClient, car_id: str, data: bytes = PNG, att_id=None, name="导航.png"):
    params = {"id": att_id or str(uuid.uuid4()), "name": name}
    headers = {"Content-Type": "image/png"}
    return c.post(f"/api/car-trips/{car_id}/attachments", params=params, content=data, headers=headers)


def insert_car_trip(
    user_id: uuid.UUID, trip_id: str | None, *, toll_entry_trip: bool = True
) -> tuple[uuid.UUID, uuid.UUID]:
    """直接在库里建一条车补、它的过路费记账和一张导航截图（PR9 的接口还没有）。返回 (车补 id, 过路费记账 id)。"""
    cid, eid = uuid.uuid4(), uuid.uuid4()
    now = clock.now()
    with db.tx() as conn:
        conn.execute(
            sa.insert(db.car_trips).values(
                id=cid,
                user_id=user_id,
                trip_id=uuid.UUID(trip_id) if trip_id else None,
                start_date=dt.date(2026, 11, 11),
                end_date=dt.date(2026, 11, 11),
                origin="无锡",
                destination="上海",
                km=100,
                created_at=now,
                updated_at=now,
            )
        )
        conn.execute(
            sa.insert(db.entries).values(
                id=eid,
                user_id=user_id,
                mode="trip" if trip_id and toll_entry_trip else "local",
                trip_id=uuid.UUID(trip_id) if trip_id and toll_entry_trip else None,
                client=None if trip_id and toll_entry_trip else "上海",
                date=dt.date(2026, 11, 11),
                amt_transport=30,
                description="过路费（车补）",
                car_trip_id=cid,
                created_at=now,
                updated_at=now,
            )
        )
    return cid, eid


def insert_nav(user_id: uuid.UUID, car_trip_id: uuid.UUID, files_dir) -> tuple[uuid.UUID, str]:
    """车补的导航截图（直接落盘 + 插库）。返回 (附件 id, 存储位置)。"""
    from app import storage

    aid = uuid.uuid4()
    key = storage.new_key(user_id, clock.now(), "png")
    p = files_dir / key
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(PNG)
    with db.tx() as conn:
        conn.execute(
            sa.insert(db.attachments).values(
                id=aid,
                user_id=user_id,
                car_trip_id=car_trip_id,
                kind="nav",
                mime="image/png",
                size=len(PNG),
                sha256="x",
                storage_key=key,
                created_at=clock.now(),
            )
        )
    return aid, key


def count(table) -> int:
    with db.tx() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()


def stored_files(files_dir) -> list:
    """FILES_DIR 里的正式文件（不含上传用的 tmp/）。"""
    return sorted(p for p in files_dir.rglob("*") if p.is_file() and "tmp" not in p.relative_to(files_dir).parts)
