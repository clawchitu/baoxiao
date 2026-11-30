"""车补单用 LibreOffice 渲染成 PDF 核对（plan.md L6-2、3.3、PR4 验收）。

LibreOffice 的排版和 Word / WPS 不一致：样例原文件在 CI 里本身就是 2 页（WPS 记的是 1 页）。所以不拿绝对页数当依据，
和样例原文件在同一环境里的页数比（把关人裁定）；「13 行常规数据一页」以电脑 Word、WPS 真机为准。

- 13 行常规数据（每行工作内容 10 个字）、20 字工作内容的一行：页数 ≤ 样例原文件的页数。
- 20 行数据能转：页数 ≥ 样例页数，20 个时间按顺序出现，「公里总计」在最后一个明细之后。
- 工作内容 20 字的一行转出来文字完整（明细行最小行高，字多换行）；对照：改回固定行高（exact）时被截掉。
本机没装 LibreOffice 时跳过；CI 上必须跑（没装就失败）。页数、文字用 poppler 的 pdfinfo / pdftotext。
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import zipfile

import pytest

from app.export.docx import fill_car_docx, time_text
from tests.golden.car import (
    DOCUMENT,
    SAMPLE,
    SAMPLE_HEADER,
    SAMPLE_RATE,
    SAMPLE_TODAY,
    TEMPLATE,
    WORK_20,
    long_work_row,
    regular_rows,
)
from tests.test_libreoffice import soffice


def poppler(tool: str) -> str:
    exe = shutil.which(tool)
    if not exe:
        if os.environ.get("CI"):
            pytest.fail(f"CI 上必须装 poppler-utils（{tool}）")
        pytest.skip(f"本机没装 {tool}")
    return exe


def make(rows) -> bytes:
    return fill_car_docx(TEMPLATE.read_bytes(), SAMPLE_HEADER, rows, SAMPLE_RATE, SAMPLE_TODAY)


def to_exact(docx: bytes) -> bytes:
    """对照：明细行改回固定行高（样例原来的 exact）。"""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == DOCUMENT:
                data = data.decode().replace('w:hRule="atLeast"', 'w:hRule="exact"').encode()
            dst.writestr(info, data)
    return out.getvalue()


@pytest.fixture(scope="module")
def rendered(tmp_path_factory) -> dict[str, tuple[int, str]]:
    """一次转完所有文件：{名字: (页数, pdftotext -raw 的文字去掉空白)}。"""
    exe = soffice()
    pdfinfo, pdftotext = poppler("pdfinfo"), poppler("pdftotext")
    tmp = tmp_path_factory.mktemp("car_pdf")
    src, out, profile = tmp / "in", tmp / "out", tmp / "profile"
    src.mkdir()
    files = {
        "rows13": make(regular_rows(13)),
        "rows20": make(regular_rows(20)),
        "long_work": make(long_work_row()),
        "long_work_exact": to_exact(make(long_work_row())),
        "sample": SAMPLE.read_bytes(),  # 对照：样例原文件本身
    }
    for name, data in files.items():
        (src / f"{name}.docx").write_bytes(data)
    proc = subprocess.run(
        [exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nolockcheck",
         "--convert-to", "pdf", "--outdir", str(out), *sorted(str(p) for p in src.glob("*.docx"))],
        capture_output=True, text=True, timeout=300,
    )  # fmt: skip
    print(proc.stdout, proc.stderr)
    assert proc.returncode == 0, proc.stderr
    result = {}
    for name in files:
        pdf = out / f"{name}.pdf"
        assert pdf.exists(), name
        info = subprocess.run([pdfinfo, str(pdf)], capture_output=True, text=True, check=True).stdout
        pages = int(re.search(r"^Pages:\s+(\d+)", info, re.M).group(1))  # type: ignore[union-attr]
        text = subprocess.run([pdftotext, "-raw", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        result[name] = (pages, re.sub(r"\s+", "", text))
        print(name, "页数", pages)
    return result


def test_13_regular_rows_no_more_pages_than_sample(rendered):
    """13 行常规数据（工作内容 10 字、换行）的页数不多于样例原文件在同一环境里的页数。
    LibreOffice 的排版和 Word / WPS 不一致（样例原文件在 CI 里就是 2 页，WPS 记的是 1 页），不拿绝对页数当依据；
    「13 行一页」以电脑 Word、WPS 真机为准（docs/device-checklist.md）。"""
    pages, text = rendered["rows13"]
    assert pages <= rendered["sample"][0]
    for t in regular_rows(13):
        assert t.work_content in text


def test_20_rows_convert_in_order(rendered):
    """20 行数据能转、页数不少于样例；20 个时间按顺序出现；「公里总计」在最后一个明细之后。"""
    pages, text = rendered["rows20"]
    assert pages >= rendered["sample"][0]
    pos = 0
    for t in regular_rows(20):
        i = text.find(time_text(t.start_date, t.end_date) + t.origin, pos)
        assert i >= 0, (time_text(t.start_date, t.end_date), text[pos : pos + 80])
        j = text.find(t.work_content, i)
        assert j >= 0, t.work_content
        pos = j + len(t.work_content)
    assert text.find("公里总计", pos) >= 0
    assert "公里总计" not in text[:pos]
    assert "总经理" in text[pos:]


def test_20_char_work_content_not_truncated(rendered):
    """最小行高、字多换行：20 字的工作内容完整出现。对照：明细行改回样例的固定行高（exact）时会被截掉，
    说明这条检查确实分得出截断。"""
    assert len(WORK_20) == 20
    pages, text = rendered["long_work"]
    assert pages <= rendered["sample"][0]
    assert WORK_20 in text
    assert WORK_20 not in rendered["long_work_exact"][1]
