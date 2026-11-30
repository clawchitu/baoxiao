"""内存（plan.md PR10 验收、内存账、REVIEW.md 12.3 第 8 条）：一个月 60 张图（每张约 300 KB）生成一版存档。

两种量法：
1. 子进程里真生成一次，量进程 RSS 峰值（Linux 读 `/proc/self/status` 的 VmHWM，macOS 没有 /proc 才用 ru_maxrss，
   见 `tests/tools/settle_memory.py`）：整个进程峰值 < 200 MB（容器上限 256 MB，
   计划给生成留的预算 200 MB），且比生成前的基线多出的部分 < 40 MB（附件一共约 18 MB，不能整个读进内存）。
   子进程是干净的：前面别的测试在本进程里留下的峰值不会算进来。
2. 本进程里用 tracemalloc 量生成期间 Python 堆的峰值 < 8 MB：zip 写磁盘、附件 1 MB 一块流式拷，xlsx / docx 只有几十 KB。
   这一项和机器无关，最稳定。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tracemalloc
import uuid
from pathlib import Path

from app import settlement

from .ledger_helpers import JPEG, local_entry, uploaded

IMAGES = 60
IMAGE_SIZE = 300 * 1024
SERVER_DIR = Path(__file__).resolve().parents[1]


def _month_with_60_images(c, clock) -> None:
    c.put("/api/me/header", json={"name": "测试甲", "dept": "测试部", "title": "", "phone_display": ""})
    for i in range(IMAGES):
        e = local_entry(c, client=f"客户{i % 20:02d}", date=f"2026-11-{i % 28 + 1:02d}", amt_office="10")
        data = JPEG + os.urandom(IMAGE_SIZE - len(JPEG))
        uploaded(c, e["id"], data)
        clock.advance(seconds=1)


def test_generate_60_images_memory(user_a, fake_clock, files_dir):
    _month_with_60_images(user_a.client, fake_clock)

    # 1. 干净的子进程，RSS 峰值
    out = subprocess.run(
        [sys.executable, "-m", "tests.tools.settle_memory", str(user_a.id), "2026-11"],
        cwd=SERVER_DIR,
        env={**os.environ, "FILES_DIR": str(files_dir)},
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    m = json.loads(out.stdout.strip().splitlines()[-1])
    print(f"\n生成 60 张图（共 {IMAGES * IMAGE_SIZE / 1024 / 1024:.1f} MB）：子进程 RSS {m}")
    assert m["peak_mb"] < 200, m
    assert m["delta_mb"] < 40, m

    # 2. 本进程，tracemalloc
    tracemalloc.start()
    try:
        row, created = settlement.generate(user_a.id, "2026-11", uuid.uuid4(), "")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert created and row.version == 2
    print(f"tracemalloc 峰值 {peak / 1024 / 1024:.2f} MB")
    assert peak < 8 * 1024 * 1024, peak
    zips = [p for p in files_dir.rglob("*.zip")]
    assert len(zips) == 2 and all(p.stat().st_size > IMAGES * IMAGE_SIZE for p in zips)
