#!/usr/bin/env python3
"""登录压测（image 工作流用，只用标准库）：并发打 /api/auth/login，手机号都是不存在的随机号。

每次登录都要算一次 argon2（19 MiB），用来确认全进程限 2 个并发之后，刷登录时容器内存守得住。
用法：python3 scripts/login-load.py <base_url> [并发数] [总次数]
任何 5xx 或连接失败都以退出码 1 结束。
"""

from __future__ import annotations

import json
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor


def one(base: str, rng: random.Random) -> int | str:
    phone = "139" + "".join(rng.choice("0123456789") for _ in range(8))
    req = urllib.request.Request(
        f"{base}/api/auth/login",
        data=json.dumps({"phone": phone, "password": "not-the-password"}).encode(),
        headers={"Content-Type": "application/json", "X-Requested-With": "baoxiao"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # noqa: BLE001
        return type(e).__name__


def main() -> int:
    base = sys.argv[1].rstrip("/")
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    total = int(sys.argv[3]) if len(sys.argv) > 3 else 400
    rng = random.Random(20261130)
    seeds = [rng.random() for _ in range(total)]
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        codes = Counter(pool.map(lambda s: one(base, random.Random(s)), seeds))
    dt = time.monotonic() - t0
    print(f"{total} 次登录、{workers} 并发，用时 {dt:.1f}s，结果 {dict(codes)}")
    bad = {k: v for k, v in codes.items() if not (isinstance(k, int) and k < 500)}
    if bad:
        print(f"有失败：{bad}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
