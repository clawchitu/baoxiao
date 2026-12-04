"""附件（plan.md PR8 验收；REVIEW.md 12.3 第 5 条）。

按文件头认类型、15 MB 上限、流式落盘、越权读取、切换类型、删除连带删文件。"""

import hashlib
import uuid

import pytest

from app import db, storage
from app.routes.attachments import MAX_SIZE

from .conftest import assert_cross_user_404
from .ledger_helpers import (
    JPEG,
    NOT_OFD_ZIP,
    OFD,
    PDF,
    PNG,
    WEBP,
    count,
    insert_car_trip,
    insert_nav,
    local_entry,
    new_trip,
    stored_files,
    trip_entry,
    upload,
    uploaded,
)


@pytest.fixture
def entry(user_a):
    return local_entry(user_a.client)


@pytest.mark.parametrize(
    ("data", "mime", "ext"),
    [
        (JPEG, "image/jpeg", "jpg"),
        (PNG, "image/png", "png"),
        (WEBP, "image/webp", "webp"),
        (PDF, "application/pdf", "pdf"),
    ],
)
def test_upload_each_type_lands_on_disk(user_a, entry, files_dir, data, mime, ext):
    """类型按文件头认（这里故意把 Content-Type 都写成 application/octet-stream）；存储位置由服务端生成。"""
    js = uploaded(user_a.client, entry["id"], data, name="../../etc/x.bin", content_type="application/octet-stream")
    assert js["mime"] == mime and js["size"] == len(data) and js["kind"] == "invoice"
    assert js["orig_name"] == "x.bin"
    files = stored_files(files_dir)
    assert len(files) == 1 and files[0].read_bytes() == data
    rel = files[0].relative_to(files_dir).as_posix()
    assert rel.startswith(f"u/{user_a.id}/2026/11/") and rel.endswith(f".{ext}")
    with db.tx() as conn:
        row = conn.execute(db.attachments.select()).one()
    assert row.sha256 == hashlib.sha256(data).hexdigest() and row.storage_key == rel
    # 临时文件不留
    assert not any((files_dir / "tmp").iterdir())


@pytest.mark.parametrize(
    "data",
    [
        b"<!doctype html><script>alert(1)</script>",
        b"GIF89a" + b"\x00" * 32,
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"RIFF\x00\x00\x00\x00WAVEfmt ",
        b"\xff\xd8",  # 半个 JPEG 头
    ],
)
def test_forged_type_rejected(user_a, entry, files_dir, data):
    """HTML 改名成 .jpg、Content-Type 也写成 image/jpeg：按文件头认不出，拒绝，不落盘不写库。"""
    r = upload(user_a.client, entry["id"], data, name="发票.jpg", content_type="image/jpeg")
    assert r.status_code == 415 and r.json()["message"] == "只能传 JPEG、PNG、WebP 图片或 PDF、OFD"
    assert stored_files(files_dir) == [] and count(db.attachments) == 0
    assert not any((files_dir / "tmp").iterdir())


def test_empty_file_rejected(user_a, entry, files_dir):
    r = upload(user_a.client, entry["id"], b"")
    assert r.status_code == 400 and count(db.attachments) == 0 and stored_files(files_dir) == []


def test_too_large_by_content_length(user_a, entry, files_dir):
    r = upload(user_a.client, entry["id"], JPEG + b"\x00" * (MAX_SIZE - len(JPEG) + 1))
    assert r.status_code == 413 and r.json()["message"] == "文件太大了，单个不能超过 15 MB"
    assert count(db.attachments) == 0 and stored_files(files_dir) == []


def test_too_large_streamed_without_length(user_a, entry, files_dir):
    """没带 Content-Length（分块传输）时边收边数，超过 15 MB 就停，临时文件删掉。"""
    chunk = b"\x00" * (1024 * 1024)

    def body():
        yield JPEG
        for _ in range(16):
            yield chunk

    r = upload(user_a.client, entry["id"], body())
    assert r.status_code == 413
    assert count(db.attachments) == 0 and stored_files(files_dir) == []
    assert not any((files_dir / "tmp").iterdir())


def test_exactly_15mb_accepted(user_a, entry, files_dir):
    data = JPEG + b"\x00" * (MAX_SIZE - len(JPEG))
    js = uploaded(user_a.client, entry["id"], data)
    assert js["size"] == MAX_SIZE and stored_files(files_dir)[0].stat().st_size == MAX_SIZE


def test_same_attachment_id_twice_is_one_attachment(user_a, entry, files_dir):
    """附件 id 由客户端生成：重传同一个 id（上一次其实成功了、只是没收到响应）不会多一张。"""
    aid = str(uuid.uuid4())
    r1 = upload(user_a.client, entry["id"], JPEG, att_id=aid)
    r2 = upload(user_a.client, entry["id"], JPEG, att_id=aid)
    assert (r1.status_code, r2.status_code) == (201, 200) and r1.json() == r2.json()
    assert count(db.attachments) == 1 and len(stored_files(files_dir)) == 1


def test_bad_params(user_a, entry):
    c = user_a.client
    assert upload(c, entry["id"], JPEG, kind="nav").status_code == 422
    assert upload(c, entry["id"], JPEG, att_id="nope").status_code == 422
    assert upload(c, str(uuid.uuid4()), JPEG).status_code == 404
    assert upload(c, "nope", JPEG).status_code == 404


def test_view_file_headers(user_a, entry):
    c = user_a.client
    img = uploaded(c, entry["id"], PNG, name="出租车发票.jpeg")
    r = c.get(f"/api/attachments/{img['id']}/file")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    cd = r.headers["content-disposition"]
    assert cd.startswith("inline;") and "filename*=UTF-8''%E5%87%BA%E7%A7%9F%E8%BD%A6%E5%8F%91%E7%A5%A8.png" in cd
    pdf = uploaded(c, entry["id"], PDF, name="电子发票.pdf", content_type="image/jpeg")
    r = c.get(f"/api/attachments/{pdf['id']}/file")
    assert r.headers["content-type"] == "application/pdf" and r.headers["content-disposition"].startswith("inline;")


def test_toggle_kind_changes_invoice_counts(user_a, entry):
    """切换「发票 ⇄ 凭证」后，记账、账本、首页的发票张数立即变（design.md 第 8 节第 12、14 条）。"""
    c = user_a.client
    att = uploaded(c, entry["id"])
    uploaded(c, entry["id"], kind="other")
    assert c.get(f"/api/entries/{entry['id']}").json()["invoice_count"] == 1
    assert c.get("/api/summary", params={"month": "2026-11"}).json()["invoice_count"] == 1
    r = c.patch(f"/api/attachments/{att['id']}", json={"kind": "other"})
    assert r.status_code == 200 and r.json()["kind"] == "other"
    got = c.get(f"/api/entries/{entry['id']}").json()
    assert (got["invoice_count"], got["other_count"]) == (0, 2)
    assert c.get("/api/summary", params={"month": "2026-11"}).json()["invoice_count"] == 0
    listed = c.get("/api/entries", params={"month": "2026-11"}).json()
    assert listed["totals"]["invoice_count"] == 0 and listed["totals"]["other_count"] == 2
    assert c.patch(f"/api/attachments/{att['id']}", json={"kind": "nav"}).status_code == 422


def test_entry_detail_lists_attachments(user_a, entry):
    c = user_a.client
    a1 = uploaded(c, entry["id"])
    a2 = uploaded(c, entry["id"], PDF, kind="other")
    got = c.get(f"/api/entries/{entry['id']}").json()
    assert {x["id"] for x in got["attachments"]} == {a1["id"], a2["id"]}
    assert {x["kind"] for x in got["attachments"]} == {"invoice", "other"}


def test_delete_attachment_removes_file(user_a, entry, files_dir):
    c = user_a.client
    att = uploaded(c, entry["id"])
    keep = uploaded(c, entry["id"], PNG)
    assert c.delete(f"/api/attachments/{att['id']}").status_code == 204
    assert c.get(f"/api/attachments/{att['id']}/file").status_code == 404
    assert [p.read_bytes() for p in stored_files(files_dir)] == [PNG]
    assert c.get(f"/api/attachments/{keep['id']}/file").status_code == 200


def test_nav_attachment_cannot_be_toggled(user_a, files_dir):
    trip = new_trip(user_a.client)
    car_id, _ = insert_car_trip(user_a.id, trip["id"])
    aid, _ = insert_nav(user_a.id, car_id, files_dir)
    r = user_a.client.patch(f"/api/attachments/{aid}", json={"kind": "invoice"})
    assert r.status_code == 409
    assert user_a.client.get(f"/api/attachments/{aid}/file").content == PNG


def test_attachment_isolation(user_a, user_b, files_dir):
    """用户乙对甲的记账传附件、看、切换、删甲的附件一律 404；甲的附件和文件都还在（越权读取）。"""
    trip = new_trip(user_a.client)
    e = trip_entry(user_a.client, trip["id"])
    att = uploaded(user_a.client, e["id"])
    assert upload(user_b.client, e["id"], JPEG).status_code == 404
    assert_cross_user_404(user_b.client, "GET", f"/api/attachments/{att['id']}/file")
    assert_cross_user_404(user_b.client, "PATCH", f"/api/attachments/{att['id']}", json={"kind": "other"})
    assert_cross_user_404(user_b.client, "DELETE", f"/api/attachments/{att['id']}")
    # 乙拿甲的附件 id 往自己的记账上传：不覆盖、不泄露
    mine = local_entry(user_b.client)
    assert upload(user_b.client, mine["id"], PNG, att_id=att["id"]).status_code == 409
    assert user_a.client.get(f"/api/attachments/{att['id']}/file").content == JPEG
    assert user_a.client.get(f"/api/entries/{e['id']}").json()["invoice_count"] == 1
    assert len(stored_files(files_dir)) == 1


def test_attachments_require_login(client):
    aid = uuid.uuid4()
    assert client.get(f"/api/attachments/{aid}/file").status_code == 401
    r = client.post(f"/api/entries/{aid}/attachments", params={"id": str(aid)}, content=JPEG)
    assert r.status_code == 401


def test_upload_needs_csrf_header(user_a, entry):
    r = user_a.client.post(
        f"/api/entries/{entry['id']}/attachments",
        params={"id": str(uuid.uuid4())},
        content=JPEG,
        headers={"X-Requested-With": ""},
    )
    assert r.status_code == 403 and count(db.attachments) == 0


def test_file_missing_on_disk_is_404_not_500(user_a, entry, files_dir):
    att = uploaded(user_a.client, entry["id"])
    for p in stored_files(files_dir):
        p.unlink()
    r = user_a.client.get(f"/api/attachments/{att['id']}/file")
    assert r.status_code == 404 and r.json()["error"] == "file_missing"


def test_insert_failure_removes_stored_file(user_a, entry, files_dir, monkeypatch):
    """写库失败（这里模拟收文件期间记账被删）时，刚落盘的文件删掉，不留孤儿。"""
    from app.routes import attachments as mod

    real = mod._insert

    def delete_entry_then_insert(values):
        user_a.client.delete(f"/api/entries/{entry['id']}")
        return real(values)

    monkeypatch.setattr(mod, "_insert", delete_entry_then_insert)
    r = upload(user_a.client, entry["id"], JPEG)
    assert r.status_code == 404
    assert stored_files(files_dir) == [] and count(db.attachments) == 0


# ---------------------------------------------------------------------------
# 存储层


def test_storage_keys_cannot_escape_root(tmp_path):
    st = storage.DiskStorage(tmp_path)
    uid = uuid.uuid4()
    for bad in (
        "../x.jpg",
        f"u/{uid}/2026/11/../../../x.jpg",
        "/etc/passwd",
        f"u/{uid}/2026/11/{uuid.uuid4()}.html",
        f"u/{uid}/2026/13/{uuid.uuid4()}.jpg",
        "",
    ):
        with pytest.raises(storage.BadKey):
            st.get(bad)
        with pytest.raises(storage.BadKey):
            st.delete(bad)


def test_storage_put_get_delete(tmp_path):
    import datetime as dt

    st = storage.DiskStorage(tmp_path)
    key = storage.new_key(uuid.uuid4(), dt.datetime(2026, 1, 5), "pdf")
    src = st.temp_path()
    src.write_bytes(PDF)
    st.put(key, src)
    assert not src.exists() and st.get(key).read_bytes() == PDF
    src2 = st.temp_path()
    src2.write_bytes(b"x")
    with pytest.raises(FileExistsError):
        st.put(key, src2)
    st.delete(key)
    st.delete(key)  # 再删一次不报错
    with pytest.raises(FileNotFoundError):
        st.get(key)


def test_stale_part_files_cleaned(tmp_path):
    import os
    import time

    st = storage.DiskStorage(tmp_path)
    old = st.temp_path()
    old.write_bytes(b"half")
    os.utime(old, (time.time() - 2 * 86400, time.time() - 2 * 86400))
    fresh = st.temp_path()
    fresh.write_bytes(b"in progress")
    st.temp_path()
    assert not old.exists() and fresh.exists()


def test_retry_same_att_id_with_new_kind(user_a, fake_clock):
    """上次其实存上了（响应丢了），用户在「没传上」的缩略图上把发票切成凭证再重试。

    重传只返回存着的那条、不改它（PR-N Codex 第 1 轮必须修 2：迟到的上传不能盖掉之后 PATCH 的改动）；
    客户端拿返回的和自己最后选的比，不一样再 PATCH（PR #6 两路必须修的要求由 uploadQueue.ensureFields 保证）。"""
    c = user_a.client
    e = local_entry(c, date="2026-11-05")
    aid = str(uuid.uuid4())
    assert upload(c, e["id"], JPEG, kind="invoice", att_id=aid).status_code == 201
    r2 = upload(c, e["id"], JPEG, kind="other", att_id=aid)
    assert r2.status_code == 200 and r2.json()["kind"] == "invoice"
    assert c.patch(f"/api/attachments/{aid}", json={"kind": "other"}).status_code == 200
    got = c.get(f"/api/entries/{e['id']}").json()
    assert (got["invoice_count"], got["other_count"]) == (0, 1)
    assert c.get("/api/summary", params={"month": "2026-11"}).json()["invoice_count"] == 0
    assert count(db.attachments) == 1


def test_concurrent_duplicate_upload_keeps_first(user_a, files_dir, monkeypatch):
    """同一个附件 id 的两次上传都过了预检、在写库时撞上：留先到的那份（类型不改），后到的删掉自己那份文件。"""
    from app.routes import attachments as mod

    c = user_a.client
    e = local_entry(c, date="2026-11-05")
    aid = str(uuid.uuid4())
    monkeypatch.setattr(mod, "_precheck", lambda *a, **k: (None, dict(mod.NO_AMOUNT)))  # 两次都在对方写库前过了预检
    assert upload(c, e["id"], JPEG, kind="invoice", att_id=aid).status_code == 201
    r = upload(c, e["id"], PNG, kind="other", att_id=aid)
    assert r.status_code == 200 and r.json()["kind"] == "invoice" and r.json()["mime"] == "image/jpeg"
    assert count(db.attachments) == 1 and len(stored_files(files_dir)) == 1


def test_ofd_invoice(user_a, entry, files_dir):
    """OFD（全电发票）：ZIP 头 + .ofd 名 + 包里有 OFD.xml 才收，存成 application/ofd，查看时直接下载。"""
    c = user_a.client
    att = uploaded(c, entry["id"], OFD, name="全电发票.ofd", content_type="application/octet-stream")
    assert att["mime"] == "application/ofd" and att["kind"] == "invoice"
    assert stored_files(files_dir)[0].suffix == ".ofd"
    r = c.get(f"/api/attachments/{att['id']}/file")
    assert r.status_code == 200 and r.content == OFD
    assert r.headers["content-disposition"].startswith("attachment;")
    assert c.get(f"/api/entries/{entry['id']}").json()["invoice_count"] == 1
    # 没有 OFD.xml 的 ZIP、不是 ZIP 的 .ofd、不叫 .ofd 的 OFD 包：都拒
    for data, name in ((NOT_OFD_ZIP, "a.ofd"), (b"hello world, not a zip", "b.ofd"), (OFD, "c.zip")):
        r = upload(c, entry["id"], data, name=name, content_type="application/octet-stream")
        assert r.status_code == 415, name
    assert count(db.attachments) == 1
