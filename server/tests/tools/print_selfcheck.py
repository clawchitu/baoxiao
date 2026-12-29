"""镜像自检：在容器里排一份发票打印版（60 张 1600×1200 的照片、60 个 PDF），看页数、耗时和子进程内存（PR-Y）。

由 .github/workflows/image.yml 拷进容器跑，只用镜像里有的东西。要有 /tmp/inv.pdf（合成发票）。
"""

import os
import resource
import sys
import time
from pathlib import Path

from PIL import Image

from app.export.invoice_print import PrintItem, make

N = 60
tmp = Path("/tmp")
items = []
for i in range(N):
    p = tmp / f"photo{i}.jpg"
    # 低分辨率的随机块放大：压出来 300–400 KB，和手机照片压缩后差不多
    Image.frombytes("RGB", (200, 150), os.urandom(200 * 150 * 3)).resize((1600, 1200)).save(p, "JPEG", quality=82)
    items.append(PrintItem("invoice", str(p), "jpg", f"发票/{i:02d}.jpg", f"{i:02d}", "测试客户 2026-12-09 照片"))
    items.append(
        PrintItem("invoice", str(tmp / "inv.pdf"), "pdf", f"发票/{i:02d}.pdf", f"{i:02d}", "测试客户 2026-12-09")
    )
t = time.monotonic()
info = make(items, tmp / "print.pdf", tmp)
took = time.monotonic() - t
peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1024 if sys.platform == "linux" else 1024 * 1024)
print(
    info,
    f"照片每张约 {(tmp / 'photo0.jpg').stat().st_size // 1024} KB，用时 {took:.1f} 秒，子进程内存峰值 {peak:.0f} MB",
)
assert info["skipped"] == [] and info["pages"] >= 2 * N / 4
assert peak < 130 and took < 60
