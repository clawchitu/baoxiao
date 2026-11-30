"""在一个干净的进程里生成一版存档，量进程 RSS 峰值（tests/test_settle_memory.py 调用）。

    python -m tests.tools.settle_memory <user_id> <YYYY-MM>

先把应用和模板都加载好（相当于容器已经在跑），记下此刻的 RSS 峰值作为基线，再生成一版，输出一行 JSON：
{"baseline_mb": …, "peak_mb": …, "delta_mb": …}。

Linux 上读 /proc/self/status 的 VmHWM（这个进程自己的 RSS 峰值）：getrusage 的 ru_maxrss 在 Linux 上跨 exec 保留，
子进程会带着父进程（pytest）的峰值，量不准（CI 上就是这样：基线 218 MB、增量 0）。
macOS 没有 /proc，用 ru_maxrss（字节）。
"""

from __future__ import annotations

import json
import resource
import sys
import uuid
from pathlib import Path


def rss_peak_mb() -> float:
    status = Path("/proc/self/status")
    if status.exists():
        for line in status.read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024  # kB
        raise RuntimeError("/proc/self/status 里没有 VmHWM")
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)


def main() -> None:
    user_id, month = uuid.UUID(sys.argv[1]), sys.argv[2]
    import app.main  # noqa: F401 —— 整个应用加载好，和容器里一样
    from app import db, settlement
    from app.export import templates

    templates.xlsx_template()
    templates.docx_template()
    with db.tx() as conn:
        settlement.preview_json(conn, user_id, month)
    baseline = rss_peak_mb()
    row, created = settlement.generate(user_id, month, uuid.uuid4(), "")
    assert created
    peak = rss_peak_mb()
    print(
        json.dumps(
            {"baseline_mb": round(baseline, 1), "peak_mb": round(peak, 1), "delta_mb": round(peak - baseline, 1)}
        )
    )


if __name__ == "__main__":
    main()
