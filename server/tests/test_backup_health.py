"""GET /healthz/backup（PR-E）：读 deploy/backup.sh 写的 status.json。不登录、不碰数据库。"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections import namedtuple

import pytest
from fastapi.testclient import TestClient

from app import backup_status, clock
from app.main import app

client = TestClient(app)
NOW = dt.datetime(2026, 11, 30, 10, 0, tzinfo=clock.TZ)


@pytest.fixture
def status(tmp_path, monkeypatch, fake_clock):
    path = tmp_path / "backup" / "status.json"
    monkeypatch.setenv("BACKUP_STATUS_FILE", str(path))

    def write(**kw):
        path.parent.mkdir(exist_ok=True)
        base = {
            "last_attempt": int((NOW - dt.timedelta(hours=7)).timestamp()),
            "last_success": int((NOW - dt.timedelta(hours=7)).timestamp()),
            "ok": True,
            "consecutive_failures": 0,
            "stage": "done",
            "dump_bytes": 123456,
            "file_count": 42,
            "disk_free_pct": 71,
        }
        base.update(kw)
        path.write_text(json.dumps(base), encoding="utf-8")
        return path

    return write


def _get():
    r = client.get("/healthz/backup")
    return r.status_code, r.json(), r


def test_ok_within_30_hours(status):
    status()
    code, body, r = _get()
    assert code == 200
    assert body["ok"] is True and "problems" not in body
    assert body["last_success"] == "2026-11-30T03:00:00+08:00" and body["hours_since_success"] == 7.0
    assert body["consecutive_failures"] == 0
    # 和 /healthz 一样的安全响应头，且不许缓存
    for path in ("/healthz/backup", "/healthz"):
        h = client.get(path).headers
        assert "frame-ancestors 'none'" in h["content-security-policy"], path
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY", path
        assert h["cache-control"] == "no-store", path


def test_no_status_file_is_503(status, monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_STATUS_FILE", str(tmp_path / "nope" / "status.json"))
    code, body, _ = _get()
    assert code == 503 and body["ok"] is False and body["problems"] == ["还没有备份记录"]


def test_stale_over_30_hours_is_503(status, fake_clock):
    status()
    fake_clock.advance(hours=23)  # 上次成功 30 小时整：还算正常
    assert _get()[0] == 200
    fake_clock.advance(minutes=1)
    code, body, _ = _get()
    assert code == 503 and body["problems"] == ["上次成功的备份在 30 小时以前"]
    assert body["hours_since_success"] == 30.0


def test_one_failure_after_recent_success_still_200(status):
    status(ok=False, stage="upload", consecutive_failures=1)
    code, body, _ = _get()
    assert code == 200 and body["consecutive_failures"] == 1


def test_never_succeeded_is_503(status):
    status(last_success=0, ok=False, consecutive_failures=3)
    code, body, _ = _get()
    assert code == 503 and body["problems"] == ["还没有成功过的备份"] and body["consecutive_failures"] == 3


@pytest.mark.parametrize("raw", ["{", "[]", '"x"', ""])
def test_unreadable_status_is_503(status, raw):
    status().write_text(raw, encoding="utf-8")
    code, body, _ = _get()
    assert code == 503 and body["problems"] == ["备份状态文件读不了"]


def test_disk_low_from_status_is_503(status):
    status(disk_free_pct=9.5)
    code, body, _ = _get()
    assert code == 503 and body["problems"] == ["磁盘剩余不到 10%"]


def test_disk_low_live_is_503(status, monkeypatch):
    """备份时磁盘还够、现在不够了：附件目录所在磁盘现量的数更小，以它为准。"""
    status(disk_free_pct=60)
    VFS = namedtuple("VFS", "f_blocks f_bavail")
    real = os.statvfs
    monkeypatch.setattr(
        backup_status.os, "statvfs", lambda p: VFS(1000, 80) if p == os.environ["FILES_DIR"] else real(p)
    )
    code, body, _ = _get()
    assert code == 503 and body["disk_free_pct"] == 8.0 and body["problems"] == ["磁盘剩余不到 10%"]


def test_body_has_no_paths_or_secrets(status, tmp_path):
    status(last_dump="db/2026/11/baoxiao-20261130-031500.dump.enc", note="BACKUP_PASSPHRASE=x")
    for raw in (client.get("/healthz/backup").text,):
        assert str(tmp_path) not in raw and "dump" not in raw and "PASSPHRASE" not in raw and "/data" not in raw


def test_no_login_needed_and_not_spa_fallback(status):
    status()
    r = TestClient(app).get("/healthz/backup")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")


def test_local_only_backup_is_200_and_says_oss_disabled(status):
    """OSS 的 AK 还没填：只在本机留了加密 dump，照样 200，正文里标 oss=disabled。"""
    status(oss="disabled", dump_key="local/baoxiao-20261130-031500.dump.enc")
    code, body, _ = _get()
    assert code == 200 and body["oss"] == "disabled" and "dump" not in str(body)
