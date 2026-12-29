"""导出对齐黄总的 11 月样例（旧 WorkBuddy 版报销包）——脱敏验收（PR-N）。

数据全是虚构的，只复现样例的结构和命名规律（~/.tomo/workspace/tmp/bx/sample-diff.md 第 4 节）：
一行（一笔或几笔记账）挂多张发票、金额按发票汇总；凭证带金额也计入；有一笔发票没金额（待补），不进表也不打包。
走完整的接口和 settlement.generate，覆盖附件排序（跟着报销单的行走）、文件夹条目、工作表名、单据张数。

行的顺序按录入先后（黄总 12/4 定，推翻 D1）。要改排序口径只改 app/rules/settle.py 的 row_sort_key，
再改下面的 EXPECTED_ROWS / EXPECTED_ZIP。
"""

import datetime as dt
import io
import re
import uuid
import zipfile
from decimal import Decimal as D

import pytest

from app import clock
from app.export import templates

from .golden.compare import parse_cells
from .ledger_helpers import JPEG, PDF, new_trip
from .test_summary_lines import full_border_styles_of

MONTH = "2026-11"
HEADER = {"name": "张三", "dept": "销售部", "title": "", "phone_display": ""}

# 报销单第 4 行起：A 地区、B 日期、C 摘要、D 小计、E 交通、F 住宿、G 招待、H 办公、I 补助（0 写「-」）
# PR-T（黄总 12/11）：出差行改成「行程名一行 + 每条摘要一行（按日期，「11.3 出差A」）」，地区纵向合并；
# 金额两种方案：merged（A，日期、金额几列也合并，只写行程总额）、lines（B，黄总定的：日期、金额每行各写各的，
# 行程名那行记行程起止日期、没写摘要的几笔和补助）。
# 本地记账、只含补贴的行不变。E（""）= 被合并的格（模板原样，空）。
E = ""
EXPECTED_ROWS = {
    "merged": [
        ("甲地", "11.3-11.4", "出差甲地", D("530"), D("300"), D("150"), "-", "-", D("80")),
        (E, E, "11.3 出差A", E, E, E, E, E, E),
        (E, E, "11.18 出差A", E, E, E, E, E, E),
        ("甲地", "11.10-11.11", "出差甲地", D("290"), D("120"), D("90"), "-", "-", D("80")),
        (E, E, "11.18 出差B-C", E, E, E, E, E, E),
        ("客户丙", "11.12", "接待客户丙", D("70.15"), "-", D("30.15"), D("40"), "-", "-"),
        ("礼品X", "11.20", "礼品+运费", D("65"), "-", "-", D("65"), "-", "-"),
        ("11.15接待某某", "11.18", "", D("28.15"), "-", D("28.15"), "-", "-", "-"),
        ("出差乙地", "11.23-11.24", "出差乙地", D("109"), "-", D("29"), "-", "-", D("80")),
        (E, E, "11.24 调试，巡检", E, E, E, E, E, E),
    ],
    "lines": [
        ("甲地", "11.3-11.4", "", D("80"), "-", "-", "-", "-", D("80")),
        (E, "11.3", "11.3 出差A", D("150"), "-", D("150"), "-", "-", "-"),
        (E, "11.18", "11.18 出差A", D("300"), D("300"), "-", "-", "-", "-"),
        ("甲地", "11.10-11.11", "", D("80"), "-", "-", "-", "-", D("80")),
        (E, "11.18", "11.18 出差B-C", D("210"), D("120"), D("90"), "-", "-", "-"),
        ("客户丙", "11.12", "接待客户丙", D("70.15"), "-", D("30.15"), D("40"), "-", "-"),
        ("礼品X", "11.20", "礼品+运费", D("65"), "-", "-", D("65"), "-", "-"),
        ("11.15接待某某", "11.18", "", D("28.15"), "-", D("28.15"), "-", "-", "-"),
        ("出差乙地", "11.23-11.24", "", D("80"), "-", "-", "-", "-", D("80")),
        (E, "11.24", "11.24 调试，巡检", D("29"), "-", D("29"), "-", "-", "-"),
    ],
}
# 纵向合并：每个出差块的地区；方案 A 再加日期、金额几列
_BLOCKS = [(4, 6), (7, 8), (12, 13)]
EXPECTED_MERGES = {
    "merged": {f"{c}{a}:{c}{b}" for a, b in _BLOCKS for c in "ABDEFGHI"},
    "lines": {f"A{a}:A{b}" for a, b in _BLOCKS},
}
TEMPLATE_MERGES = {"A29:I29", "C28:I28", "C26:I26", "A1:I1", "A27:B27", "C27:I27"}
REGIONS = ["甲地", "甲地", "客户丙", "礼品X", "11.15接待某某", "出差乙地"]


# 附件编号跟着报销单的行走（PR-T：出差行按报销单上的摘要行，11.3 那笔在 11.18 那笔前面）；
# 「本笔第几张」发票和凭证一起数；日期是记账日期
EXPECTED_ZIP = [
    "科希家报销单_2026-11.xlsx",
    "发票打印版_2026-11.pdf",  # PR-Y：样例里没有，黄总 12/29 要的
    "发票/",
    "其他凭证/",
    "发票/01_甲地_2026-11-03_1.pdf",
    "发票/02_甲地_2026-11-18_1.pdf",
    "发票/03_甲地_2026-11-18_2.pdf",
    "发票/04_甲地_2026-11-18_1.pdf",
    "发票/05_甲地_2026-11-18_2.pdf",
    "发票/06_甲地_2026-11-18_3.pdf",
    "发票/07_客户丙_2026-11-12_1.pdf",
    "发票/08_客户丙_2026-11-12_2.pdf",
    "发票/09_礼品X_2026-11-20_1.pdf",
    "其他凭证/01_礼品X_2026-11-20_2.jpg",
    "发票/10_11.15接待某某_2026-11-18_1.pdf",
    "发票/11_出差乙地_2026-11-24_1.pdf",
]


@pytest.fixture(params=["merged", "lines"])
def layout(request, monkeypatch):
    monkeypatch.setattr("app.rules.settle.SUMMARY_LAYOUT", request.param)
    return request.param


@pytest.fixture
def built(user_a, fake_clock, layout):
    """按样例的录入顺序造 8 笔记账（每录一条时钟走 1 秒）；返回 (客户端, {zip 里的名字: 原文件})。"""
    c = user_a.client
    fake_clock.t = dt.datetime(2026, 11, 27, 9, 0, tzinfo=clock.TZ)
    assert c.put("/api/me/header", json=HEADER).status_code == 200
    a = new_trip(c, region="甲地", start="2026-11-03", end="2026-11-04")
    b = new_trip(c, region="甲地", start="2026-11-10", end="2026-11-11")
    y = new_trip(c, region="出差乙地", start="2026-11-23", end="2026-11-24")
    files: dict[str, bytes] = {}
    n = iter(range(1000))

    def entry(date, desc, *, trip=None, client=None):
        fake_clock.advance(seconds=1)
        body = {"id": str(uuid.uuid4()), "date": date, "description": desc, "amount_mode": "attachments"}
        body.update({"mode": "trip", "trip_id": trip["id"]} if trip else {"mode": "local", "client": client})
        r = c.post("/api/entries", json=body)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def att(eid, category, amount, *, kind="invoice", zip_name=None):
        fake_clock.advance(seconds=1)
        data = (PDF if kind == "invoice" else JPEG) + f"%{next(n)}".encode()
        params = {"id": str(uuid.uuid4()), "kind": kind, "name": "x", "category": category}
        if amount:
            params["amount"] = amount
        ctype = "application/pdf" if kind == "invoice" else "image/jpeg"
        r = c.post(f"/api/entries/{eid}/attachments", params=params, content=data, headers={"Content-Type": ctype})
        assert r.status_code == 201, r.text
        if zip_name:
            files[zip_name] = data

    e1 = entry("2026-11-18", "出差A", trip=a)  # 在行程外，L6-9 允许
    att(e1, "amt_transport", "100.00", zip_name="发票/02_甲地_2026-11-18_1.pdf")
    att(e1, "amt_transport", "200.00", zip_name="发票/03_甲地_2026-11-18_2.pdf")
    e2 = entry("2026-11-03", "出差A", trip=a)
    att(e2, "amt_lodging", "150.00", zip_name="发票/01_甲地_2026-11-03_1.pdf")
    e3 = entry("2026-11-18", "出差B-C", trip=b)
    att(e3, "amt_transport", "70.00", zip_name="发票/04_甲地_2026-11-18_1.pdf")
    att(e3, "amt_transport", "50.00", zip_name="发票/05_甲地_2026-11-18_2.pdf")
    att(e3, "amt_lodging", "90.00", zip_name="发票/06_甲地_2026-11-18_3.pdf")
    e4 = entry("2026-11-12", "接待客户丙", client="客户丙")
    att(e4, "amt_entertain", "40.00", zip_name="发票/07_客户丙_2026-11-12_1.pdf")
    att(e4, "amt_lodging", "30.15", zip_name="发票/08_客户丙_2026-11-12_2.pdf")
    e5 = entry("2026-11-20", "礼品+运费", client="礼品X")
    att(e5, "amt_entertain", "10.00", zip_name="发票/09_礼品X_2026-11-20_1.pdf")
    att(e5, "amt_entertain", "55.00", kind="other", zip_name="其他凭证/01_礼品X_2026-11-20_2.jpg")
    e6 = entry("2026-11-18", "", client="11.15接待某某")  # 摘要空
    att(e6, "amt_lodging", "28.15", zip_name="发票/10_11.15接待某某_2026-11-18_1.pdf")
    e7 = entry("2026-11-24", "调试，巡检", trip=y)
    att(e7, "amt_lodging", "29.00", zip_name="发票/11_出差乙地_2026-11-24_1.pdf")
    e8 = entry("2026-11-25", "", client="客户丁")
    att(e8, "amt_office", "")  # 发票没认出金额：这一笔待补
    return c, files


def test_sample_structure(built, layout):
    c, files = built
    rows = EXPECTED_ROWS[layout]
    p = c.get(f"/api/settle/{MONTH}/preview").json()
    assert [x["client"] for x in p["pending_entries"]] == ["客户丁"]
    assert [r["region"] for r in p["rows"]] == REGIONS
    assert p["totals"]["row_count"] == len(rows) and p["totals"]["sheet_count"] == 1
    head = "出差甲地" if layout == "merged" else ""  # 方案 B 第一行摘要留空（黄总）
    assert p["rows"][0]["summary_lines"] == [head, "11.3 出差A", "11.18 出差A"]
    assert p["totals"]["invoice_count"] == 11
    r = c.post(
        f"/api/settle/{MONTH}/generate", json={"id": str(uuid.uuid4()), "remark": "", "include_pending_ack": True}
    )
    assert r.status_code == 201, r.text
    raw = c.get(f"/api/settlements/{r.json()['id']}/download", params={"file": "zip"}).content

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert zf.testzip() is None
        # 1. 文件清单和先后完全一样；待补那笔的票不在里面；没有车补单、没有导航截图文件夹
        assert [i.filename for i in zf.infolist()] == EXPECTED_ZIP
        assert {i.compress_type for i in zf.infolist()} == {zipfile.ZIP_STORED}
        assert [i.filename for i in zf.infolist() if i.is_dir()] == ["发票/", "其他凭证/"]
        for name, data in files.items():
            assert zf.read(name) == data, name
        xlsx = zf.read("科希家报销单_2026-11.xlsx")

    with zipfile.ZipFile(io.BytesIO(xlsx)) as x, zipfile.ZipFile(io.BytesIO(templates.xlsx_template())) as t:
        # 2. 工作表名是结算月；sheet1、workbook 以外的部件和模板逐字节相同
        assert b'name="202611"' in x.read("xl/workbook.xml") and b"202601" not in x.read("xl/workbook.xml")
        for name in t.namelist():
            # PR-T：styles.xml 只在后面追加「四边细线」的样式（见 test_summary_lines），别的部件逐字节相同
            if name not in ("xl/worksheets/sheet1.xml", "xl/workbook.xml", "xl/styles.xml"):
                assert x.read(name) == t.read(name), name
        sheet_xml = x.read("xl/worksheets/sheet1.xml")
        _, cells = parse_cells(sheet_xml)
        _, tpl = parse_cells(t.read("xl/worksheets/sheet1.xml"))

    def val(ref):
        return cells[ref][3]

    # 3. 第 4–13 行逐格（值和类型）；第 14–24 行没有内容；第 4–24 行每个格四边都有线（黄总 12/11）
    for i, want in enumerate(rows):
        r = 4 + i
        got = tuple(val(f"{col}{r}") for col in "ABCDEFGHI")
        assert got == want, r
        assert cells[f"C{r}"][1] == "inlineStr"  # 摘要空也是空字符串，不补字
    merges = re.findall(rb'<mergeCell ref="([A-Z0-9:]+)"/>', sheet_xml)
    assert len(merges) == len(set(merges))
    assert {m.decode() for m in merges} == TEMPLATE_MERGES | EXPECTED_MERGES[layout]
    assert re.search(rb'<mergeCells count="(\d+)">', sheet_xml).group(1) == str(len(merges)).encode()  # type: ignore[union-attr]
    for r in range(4 + len(rows), 25):
        for col in "ABCDEFGHI":
            ref = f"{col}{r}"
            assert cells[ref][1:] == (tpl.get(ref) or (None, "n", None, ""))[1:], ref
    grid, full = full_border_styles_of(xlsx)
    assert sorted(ref for ref, cell in grid.items() if cell[0] not in full) == []
    # 4. 表头：姓名、填表日期、部门、单据张数只数发票（不数凭证、不数待补那笔）；备注不写
    assert (val("A2"), val("C2"), val("E2"), val("H2")) == ("员工姓名：张三", "26-11-27", "销售部", "11张")
    assert cells.get("C27") == tpl.get("C27")
    # 5. 合计缓存值和总计（D25 = 各行小计之和，独立算出来）
    total = sum(row[3] for row in rows if row[3] != E)
    assert total == D("1092.30")
    assert val("D25") == total and "J25" not in cells  # 框外的核对数字去掉了（PR-W）
    assert val("A28") == "总计：1092.30"
    # 6. 补贴：三趟各 80；本地行「-」
    assert [val(f"I{r}") for r in (4, 7, 9, 10, 11, 12)] == [D("80"), D("80"), "-", "-", "-", D("80")]
