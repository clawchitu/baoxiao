"""打印出来的字真的变大了（PR-X，黄总 12/29「生成表格的字号再调大一号」）。

报销单打印是「缩放到一页宽」：只改字号、表跟着变宽的话，缩放会把字又缩回去。这里转成 PDF 量字的实际高度，
和模板原来的字号（legacy 排法，字号没动）比。本机没装 LibreOffice 时跳过，CI 上必须跑。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import subprocess
from decimal import Decimal as D

import pytest

from app.export.xlsx import fill_xlsx
from app.rules import Header
from tests.test_libreoffice import soffice
from tests.test_libreoffice_docx import poppler
from tests.test_summary_width import LONG, TPL, month_sheets

PAGES: dict[str, list[list[str]]] = {}  # 名字 → 每页的词
HEADER = Header("测试甲", "测试部")
DAY = dt.date(2026, 12, 29)


REGION, REMARK, LABEL = (
    "呼和浩特市新城区如意开发区和林格尔县盛乐经济园区",
    "备注很长要换行显示完整" * 9,
    "办公和耗材费用",
)


def wide_sheet() -> bytes:
    """最容易放不下的：大额金额、长地区、满长的备注、7 个字的「办公费」表头。"""
    [sh] = month_sheets(["大额"])
    row = dataclasses.replace(sh.rows[0], region=REGION, details=(), entertain=D("9999999.98"), office=D("9999999.97"))
    return fill_xlsx(TPL, dataclasses.replace(sh, rows=(row,)), Header("测试甲", "测试部", REMARK, LABEL), DAY)


def label_sheet(header: Header) -> bytes:
    return fill_xlsx(TPL, month_sheets(["打车"])[0], header, DAY)


@pytest.fixture(scope="module")
def pdfs(tmp_path_factory) -> dict[str, tuple[int, dict[str, float]]]:
    """{名字: (页数, {词: 打印高度（磅）})}"""
    exe, pdftotext = soffice(), poppler("pdftotext")
    tmp = tmp_path_factory.mktemp("print_size")
    files = {
        "old.xlsx": fill_xlsx(TPL, month_sheets(["打车"], "legacy")[0], HEADER, DAY),
        "short.xlsx": fill_xlsx(TPL, month_sheets(["打车"])[0], HEADER, DAY),
        "long.xlsx": fill_xlsx(TPL, month_sheets(["打车", LONG, LONG])[0], HEADER, DAY),
        "wide.xlsx": wide_sheet(),
        "label4.xlsx": label_sheet(Header("张" * 13, "华东区域市场营销部", "", "耗材费用")),
        "label8.xlsx": label_sheet(Header("甲", "乙", "", "办公费（含耗材）")),
    }
    for name, data in files.items():
        (tmp / name).write_bytes(data)
    subprocess.run(
        [exe, f"-env:UserInstallation={(tmp / 'profile').as_uri()}", "--headless", "--norestore", "--nolockcheck",
         "--convert-to", "pdf", "--outdir", str(tmp), *(str(tmp / n) for n in files)],
        capture_output=True, text=True, timeout=300, check=True,
    )  # fmt: skip
    out = {}
    for name in files:
        pdf = tmp / (name.rsplit(".", 1)[0] + ".pdf")
        xml = subprocess.run([pdftotext, "-bbox", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        words: dict[str, float] = {}
        for y0, y1, w in re.findall(r'yMin="([\d.]+)" xMax="[\d.]+" yMax="([\d.]+)">([^<]*)<', xml):
            words.setdefault(w, float(y1) - float(y0))
        out[name] = (xml.count("<page "), words)
        PAGES[name] = [re.findall(r">([^<]*)</word>", p) for p in xml.split("<page ")[1:]]
        print(name, out[name][0], {k: round(v, 2) for k, v in list(words.items())[:12]})
    return out


@pytest.mark.parametrize("name", ["short.xlsx", "long.xlsx"])
def test_xlsx_prints_bigger_on_one_page(pdfs, name):
    """摘要短：每处都大一成以上。摘要列宽到上限（整张表缩得最小）时，也不比原来摘要短的时候小。"""
    (_, old), (pages, new) = pdfs["old.xlsx"], pdfs[name]
    assert pages == 1
    for word in ("地区", "南京", "合计：", "交通费"):
        assert new[word] >= old[word] * (1.1 if name == "short.xlsx" else 1), word
    assert not any("#" in w for w in new)


def test_wide_contents_are_complete_in_print(pdfs):
    """大额不变 ####，长地区、备注、改过名的表头一个字不少。"""
    [words] = PAGES["wide.xlsx"]
    text = "".join(words)
    assert "#" not in text and "9999999.98" in words and "9999999.97" in words and "20000239.95" in words
    # 换行的格左右几列的字会穿插着抽出来：按字数核对
    for part in (REGION, REMARK, LABEL):
        for ch in set(part):
            assert text.count(ch) >= part.count(ch), (part, ch)


def test_renamed_office_label_takes_the_lines_its_row_has(pdfs):
    """金额小、「办公费」列没被撑宽时：4 个字印成一行，8 个字最多印成两行，和行高对得上，不会被裁掉半截；
    长姓名、长部门名也一个字不少（PR #31 两路评审第 1 轮）。被裁的字在 PDF 里仍抽得出来，所以要看分了几行。"""
    [four], [eight] = PAGES["label4.xlsx"], PAGES["label8.xlsx"]
    assert "耗材费用" in four
    label = "办公费（含耗材）"  # 每行断在哪个字，各家字体不一样
    parts = [w for w in eight if set(w) <= set(label)]
    assert len(parts) <= 2 and "".join(parts) == label, eight
    text = "".join(four)
    assert text.count("张") == 13 + 1  # 还有「0张」
    assert all(ch in text for ch in "华东区域市场营销部")
