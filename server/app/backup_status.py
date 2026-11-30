"""备份健康检查（PR-E）：读 deploy/backup.sh 每次写的 status.json，给 GET /healthz/backup 用。

- 判定：上次备份成功在 30 小时内，且磁盘剩余 > 10%。没有 status.json（刚上线还没备份过）也算不正常。
  只失败一次不算（每天一次，失败一次后 30 小时到点自然会报），连续失败次数只放进正文给人看。
- 磁盘剩余取两者里小的那个：这里现量附件目录所在磁盘（`FILES_DIR`），和 status.json 里备份时量的
  （备份脚本量的是 /data/baoxiao 和 Docker 数据目录，Postgres 的数据在后者）。
- 本机探测（元辉仓库的 PROBE_SITES）不是 200 就发 Bark，所以正文只给原因，不带密钥、路径、文件名。
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from . import clock

DEFAULT_STATUS_FILE = "/data/backup/status.json"
STALE_HOURS = 30
MIN_FREE_PCT = 10


def status_file() -> Path:
    return Path(os.environ.get("BACKUP_STATUS_FILE", DEFAULT_STATUS_FILE))


def _live_free_pct() -> float | None:
    raw = os.environ.get("FILES_DIR")
    if not raw:
        return None
    try:
        st = os.statvfs(raw)
    except OSError:
        return None
    if st.f_blocks <= 0:
        return None
    return st.f_bavail * 100 / st.f_blocks


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _num(v) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def check() -> tuple[bool, dict]:
    """(是否正常, 响应正文)。"""
    problems: list[str] = []
    body: dict = {}
    try:
        st = json.loads(status_file().read_text(encoding="utf-8"))
        if not isinstance(st, dict):
            raise ValueError
    except FileNotFoundError:
        st = None
        problems.append("还没有备份记录")
    except (OSError, ValueError):
        st = None
        problems.append("备份状态文件读不了")

    now = clock.now()
    if st is not None:
        last = _int(st.get("last_success"))
        fails = _int(st.get("consecutive_failures"))
        if fails is not None:
            body["consecutive_failures"] = fails
        if st.get("oss") in ("enabled", "disabled"):
            body["oss"] = st["oss"]  # OSS 的 AK 还没填时只在本机留 dump：照样算正常，正文里标出来
        if not last:
            problems.append("还没有成功过的备份")
        else:
            at = dt.datetime.fromtimestamp(last, clock.TZ)
            hours = max((now - at).total_seconds() / 3600, 0)
            body["last_success"] = at.isoformat(timespec="seconds")
            body["hours_since_success"] = round(hours, 1)
            if hours > STALE_HOURS:
                problems.append(f"上次成功的备份在 {STALE_HOURS} 小时以前")

    frees = [x for x in (_live_free_pct(), _num(st.get("disk_free_pct")) if st else None) if x is not None]
    if frees:
        free = min(frees)
        body["disk_free_pct"] = round(free, 1)
        if free <= MIN_FREE_PCT:
            problems.append(f"磁盘剩余不到 {MIN_FREE_PCT}%")

    ok = not problems
    return ok, {"ok": ok, **({"problems": problems} if problems else {}), **body}
