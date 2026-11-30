"""车补单的黄金样本和测试数据（全部虚构）。比对以 XML 解析为准。

样例 `reference/car/车补单_虚构样例.docx` 就是车补单的黄金样本（plan.md 3.3）：用样例里的数据填模板，逐格比文字
（忽略空格），其余部件逐字节比。
"""

from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from pathlib import Path

from app.rules import CarHeader, CarTrip

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "reference" / "car" / "车补单_虚构样例.docx"
TEMPLATE = ROOT / "templates" / "车补报销单模板.docx"
DOCUMENT = "word/document.xml"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 样例里的数据（reference/README.md）
SAMPLE_HEADER = CarHeader("张三", "市场", "市场", "13800000000")
SAMPLE_ROWS = (CarTrip(dt.date(2026, 11, 3), dt.date(2026, 11, 4), "无锡", "苏州", Decimal("137"), True, "拜访客户"),)
SAMPLE_RATE = Decimal("1.5")
SAMPLE_TODAY = dt.date(2026, 11, 30)

# 刻意差异（plan.md L6-2）：明细第 1 行「其他说明」新版写「往返」，样例是空的。比对只豁免这一格。
EXEMPT_CELL = ("table", 5, 5)

PLACES = ["无锡-苏州", "无锡-上海", "无锡-常州", "无锡-南京", "无锡-杭州", "无锡-宜兴", "无锡-江阴"]
WORK_10 = ["拜访客户洽谈年度合同", "设备安装调试现场验收", "参加供应商季度评审会", "陪同客户考察生产车间"]
WORK_20 = "拜访客户洽谈明年框架合同并现场核对设备清单"  # 20 字（工作内容上限，L6-2）


def regular_rows(n: int) -> list[CarTrip]:
    """n 行常规数据：每行工作内容 10 个字，说明带几个字。"""
    out = []
    for i in range(n):
        day = 1 + i % 28
        origin, dest = PLACES[i % len(PLACES)].split("-")
        out.append(
            CarTrip(
                dt.date(2026, 11, day),
                dt.date(2026, 11, min(day + 1, 30)),
                origin,
                dest,
                Decimal("139.5") if i % 3 == 0 else Decimal(200 + i),
                i % 4 != 0,
                WORK_10[i % len(WORK_10)],
                "顺路送样品" if i % 5 == 0 else "",
            )
        )
    return out


def long_work_row() -> list[CarTrip]:
    return [CarTrip(dt.date(2026, 11, 3), dt.date(2026, 11, 4), "无锡", "苏州", Decimal("137"), True, WORK_20)]


def _text(el: ET.Element) -> str:
    return "".join(t.text or "" for t in el.iter(W + "t"))


def parse_docx(docx: bytes) -> dict[tuple, str]:
    """`document.xml` → {("para", 序号): 文字, ("table", 行, 格): 文字}，行、格从 1 起，文字去掉所有空白。"""
    with zipfile.ZipFile(io.BytesIO(docx)) as z:
        root = ET.fromstring(z.read(DOCUMENT))
    body = root.find(W + "body")
    assert body is not None
    out: dict[tuple, str] = {}
    np = 0
    tables = 0
    for el in body:
        if el.tag == W + "p":
            np += 1
            out[("para", np)] = re.sub(r"\s+", "", _text(el))
        elif el.tag == W + "tbl":
            tables += 1
            assert tables == 1, "车补单只有一张表"
            for r, tr in enumerate(el.findall(W + "tr"), 1):
                for c, tc in enumerate(tr.findall(W + "tc"), 1):
                    out[("table", r, c)] = re.sub(r"\s+", "", _text(tc))
    return out


def compare_with_sample(new: bytes, sample: bytes) -> list[str]:
    """逐格比文字（忽略空白），只豁免 EXEMPT_CELL。返回差异列表，空 = 一致。"""
    a, b = parse_docx(sample), parse_docx(new)
    diffs = []
    for key in sorted(set(a) | set(b), key=str):
        if key == EXEMPT_CELL:
            continue
        if a.get(key) != b.get(key):
            diffs.append(f"{key}: 样例 {a.get(key)!r}，新版 {b.get(key)!r}")
    return diffs
