"""打印出来的字真的变大了（PR-X，黄总 12/29「生成表格的字号再调大一号」）。

报销单打印是「缩放到一页宽」：只改字号、表跟着变宽的话，缩放会把字又缩回去。这里转成 PDF 量字的实际高度，
和模板原来的字号（legacy 排法，字号没动）比。本机没装 LibreOffice 时跳过，CI 上必须跑。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import subprocess
import zipfile
from decimal import Decimal as D

import pytest

from app.export.docx import time_text
from app.export.xlsx import fill_xlsx
from app.rules import Header
from tests.golden.car import SAMPLE, TEMPLATE, WORK_10, regular_rows
from tests.test_libreoffice import soffice
from tests.test_libreoffice_docx import make, poppler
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
        "car.docx": make(regular_rows(5)),
        "car13.docx": make(regular_rows(13)),
        "car20.docx": make(regular_rows(20)),
        "sample.docx": SAMPLE.read_bytes(),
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


def test_car_form_prints_bigger_without_more_pages(pdfs):
    (old_pages, old), (pages, new) = pdfs["sample.docx"], pdfs["car.docx"]
    assert pages <= old_pages
    for word in ("职务", "地点", "报销人", "员工车补费用报销单"):
        assert new[word] >= old[word] * 1.05, word


def test_wide_contents_are_complete_in_print(pdfs):
    """大额不变 ####，长地区、备注、改过名的表头一个字不少。"""
    [words] = PAGES["wide.xlsx"]
    text = "".join(words)
    assert "#" not in text and "9999999.98" in words and "9999999.97" in words and "20000239.95" in words
    # 换行的格左右几列的字会穿插着抽出来：按字数核对
    for part in (REGION, REMARK, LABEL):
        for ch in set(part):
            assert text.count(ch) >= part.count(ch), (part, ch)


def test_car_rows_stay_whole_and_as_many_per_page(pdfs):
    """13 行明细和放大之前一样都在第一页；20 行时每条明细不拆到两页（PR #29 两路评审第 1 轮）。"""
    first = "".join(PAGES["car13.docx"][0])
    for t in regular_rows(13):
        assert time_text(t.start_date, t.end_date) in first, t
    assert first.count("无锡-") == 13
    for page in PAGES["car20.docx"]:
        text = "".join(page)
        # 每条的「起点-终点」和工作内容两半在同一页
        n = text.count("无锡-")
        assert sum(text.count(w[:6]) for w in WORK_10) == n
        assert sum(text.count(w[6:]) for w in WORK_10) == n


def test_car_template_sizes():
    """11→12、12→14、14→16、22→24；联系电话留在 12（14 号放不下 11 位）。"""
    with zipfile.ZipFile(TEMPLATE) as z:
        xml = z.read("word/document.xml").decode()
    sizes = {}
    for run in re.findall(r"<w:r>[\s\S]*?</w:r>", xml):
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)", run)).strip()
        sizes.setdefault(text, set()).update(re.findall(r'<w:sz w:val="(\d+)"', run))
    assert sizes["员工车补费用报销单"] == {"48"} and sizes["姓名"] == sizes["{{name}}"] == {"32"}
    assert sizes["地点"] == sizes["{{km_total}}"] == {"28"} and sizes["{{place}}"] == sizes["{{phone}}"] == {"24"}


@pytest.mark.parametrize(("dept", "size"), [("市场部", "32"), ("市场营销部", "28")])
def test_car_header_cell_falls_back_when_too_long(dept, size):
    from app.export.docx import fill_document_xml
    from app.rules import CarHeader

    with zipfile.ZipFile(TEMPLATE) as z:
        xml = z.read("word/document.xml").decode()
    out = fill_document_xml(xml, CarHeader("测试甲", dept, "工程师", "13800000001"), regular_rows(1), D("1.5"), DAY)
    run = re.search(r"<w:r>(?:(?!</w:r>)[\s\S])*?<w:t>" + dept + "</w:t></w:r>", out)
    assert run and re.findall(r'<w:sz w:val="(\d+)"', run[0]) == [size]
