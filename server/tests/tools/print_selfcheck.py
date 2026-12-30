"""镜像自检：在容器里排一份发票打印版（60 张 1600×1200 的照片、60 个 PDF），
看页数、耗时和子进程内存；再排几个特别大的（PR-Y）。

由 .github/workflows/image.yml 拷进容器跑，只用镜像里有的东西。要有 /tmp/inv.pdf（合成发票）。
"""

import os
import resource
import sys
import time
from pathlib import Path

import pikepdf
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


def peak() -> float:
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1024 if sys.platform == "linux" else 1024 * 1024)


t = time.monotonic()
info = make(items, tmp / "print.pdf", tmp)
took = time.monotonic() - t
print(
    info,
    f"照片每张约 {(tmp / 'photo0.jpg').stat().st_size // 1024} KB，用时 {took:.1f} 秒，子进程内存峰值 {peak():.0f} MB",
)
assert info["skipped"] == [] and info["pages"] >= 2 * N / 4
assert peak() < 130 and took < 60

# 很大的图、画出来很大的 PDF：排得进来或者写明，子进程内存不越过上限，别的照排（PR #32 Codex 第 1 轮）。
big = [("a.jpg", "jpg"), ("b.png", "png"), ("c.png", "png"), ("d.pdf", "pdf"), ("e.pdf", "pdf"), ("f.pdf", "pdf")]
Image.new("L", (8000, 6000), 200).save(tmp / "a.jpg", "JPEG")
Image.new("L", (4000, 3000), 200).convert("P").save(tmp / "b.png", "PNG", transparency=3)
Image.new("L", (9000, 5500), 200).save(tmp / "c.png", "PNG")
with pikepdf.open(tmp / "inv.pdf") as pdf:
    pdf.pages[0].mediabox = [0, 0, 14400, 14400]
    pdf.save(tmp / "d.pdf")
Image.new("L", (5100, 6600), 200).save(tmp / "e.pdf", "PDF", resolution=600)
with pikepdf.open(tmp / "inv.pdf") as pdf:  # 1000 页
    for _ in range(999):
        pdf.pages.append(pdf.pages[0])
    pdf.save(tmp / "f.pdf")
items = [PrintItem("invoice", str(tmp / n), e, f"发票/{n}", "01", "大文件") for n, e in big]
items.append(PrintItem("invoice", str(tmp / "inv.pdf"), "pdf", "发票/ok.pdf", "05", "正常的"))
t = time.monotonic()
info = make(items, tmp / "big.pdf", tmp)
print(info, f"用时 {time.monotonic() - t:.1f} 秒，子进程内存峰值 {peak():.0f} MB")
assert [x["name"] for x in info["skipped"]] == ["发票/c.png"]
assert peak() < 170
