"""合计类公式用 LibreOffice 重算核对（plan.md 3.3）：D25–I25、A28 的重算结果要等于我们写的缓存值
（表格框外的 J25 已去掉，PR-W：重算后也得是空的）。

为确认 LibreOffice 真的重算了而不是读缓存，每份文件另做一份把这些缓存值清空的副本一起转换，两份结果都要对。
C28 的大写用了 [dbnum2]，LibreOffice 不一定和 Excel 一样，不拿它当依据（只打印出来）。
本机没装 LibreOffice 时跳过；CI 上必须跑（没装就失败）。
"""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from app.export.xlsx import fill_xlsx
from app.rules import build_sheets
from tests.golden import scenarios
from tests.golden.compare import parse_cells
from tests.golden.original import TEMPLATE

SHEET = "xl/worksheets/sheet1.xml"
CHECKED = ["D25", "E25", "F25", "G25", "H25", "I25", "A28"]
# 总是重算（OOXMLRecalcMode 0），不弹框；用独立的用户目录，不读别的配置
PROFILE_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load">
<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""
# 逗号分隔、双引号、UTF-8、从第 1 行起、不按显示格式导出（拿原始值）
CSV_FILTER = "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false"


def soffice() -> str:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        if os.environ.get("CI"):
            pytest.fail("CI 上必须装 LibreOffice（libreoffice-calc-nogui）")
        pytest.skip("本机没装 LibreOffice")
    return exe


def clear_cache(xlsx: bytes) -> bytes:
    """公式格的缓存值清空（回到模板那样的 <v></v>），其他不动。"""

    def strip(xml: str) -> str:
        return re.sub(r'(<c r="[A-Z]+\d+"[^>]*?)( t="str")?>(<f>[\s\S]*?</f>)<v>[^<]*</v>', r"\1>\3<v></v>", xml)

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == SHEET:
                data = strip(data.decode()).encode()
            dst.writestr(info, data)
    return out.getvalue()


def cell_of(rows: list[list[str]], ref: str) -> str:
    col, r = ref[0], int(ref[1:])
    line = rows[r - 1] if r - 1 < len(rows) else []
    i = ord(col) - 65
    return line[i] if i < len(line) else ""


def test_libreoffice_recalc_matches_cached_values(tmp_path: Path):
    exe = soffice()
    tpl = TEMPLATE.read_bytes()
    files: dict[str, bytes] = {}
    for make, month in [
        (scenarios.multi_day_trip, "2026-11"),
        (scenarios.dedupe_and_zero, "2026-11"),
        (scenarios.exactly_21_rows, "2026-11"),  # 含 E15
        (scenarios.rows_22, "2026-11"),  # 两张
        (scenarios.three_months, "2026-12"),
        (scenarios.xml_special_chars, "2026-11"),
    ]:
        sc = make()
        for sheet in build_sheets(month, sc.trips, sc.entries, sc.attachments):
            files[f"{make.__name__}_{sheet.index}"] = fill_xlsx(tpl, sheet, sc.header, scenarios.TODAY)
    src = tmp_path / "in"
    src.mkdir()
    for name, data in files.items():
        (src / f"{name}.xlsx").write_bytes(data)
        cleared = clear_cache(data)
        cleared_cells = parse_cells(zipfile.ZipFile(io.BytesIO(cleared)).read(SHEET))[1]
        assert all(cleared_cells[ref][3] == "" for ref in CHECKED + ["C28"]), name
        (src / f"{name}__cleared.xlsx").write_bytes(cleared)

    profile = tmp_path / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE_XCU, encoding="utf-8")
    out = tmp_path / "out"
    inputs = sorted(str(p) for p in src.glob("*.xlsx"))
    proc = subprocess.run(
        [exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nolockcheck",
         "--convert-to", CSV_FILTER, "--outdir", str(out), *inputs],
        capture_output=True, text=True, timeout=300,
    )  # fmt: skip
    print(proc.stdout, proc.stderr)
    assert proc.returncode == 0, proc.stderr

    for name, data in files.items():
        ours = parse_cells(zipfile.ZipFile(io.BytesIO(data)).read(SHEET))[1]
        for variant in (name, f"{name}__cleared"):
            text = (out / f"{variant}.csv").read_text(encoding="utf-8")
            rows = list(csv.reader(io.StringIO(text)))
            assert cell_of(rows, "J25") == "", variant
            for ref in CHECKED:
                got, want = cell_of(rows, ref), ours[ref][3]
                if ref == "A28":
                    assert got == want, (variant, ref, got, want)
                else:
                    assert Decimal(got).quantize(Decimal("0.01")) == want, (variant, ref, got, want)
            print(variant, "C28（仅供参考）:", cell_of(rows, "C28"), "我们写的:", ours["C28"][3])
