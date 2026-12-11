"""黄金样本：同一份场景数据，原版 v13 出一份 xlsx，新代码（policy="original"）出一份，按 compare.py 比对。"""

from __future__ import annotations

import dataclasses
import io
import zipfile
from pathlib import Path

import pytest

from app.export.xlsx import fill_xlsx
from app.rules import build_sheets

from . import scenarios
from .compare import compare_xlsx, parse_cells
from .original import TEMPLATE, Original

TEMPLATE_BYTES = TEMPLATE.read_bytes()


def new_sheets(sc: scenarios.Scenario, month: str, policy: str = "original"):
    # 原版 v13 是一个行程一行（摘要用「、」连起来）：比对用 legacy 排法（PR-T）
    return build_sheets(month, sc.trips, sc.entries, sc.attachments, policy=policy, layout="legacy")  # type: ignore[arg-type]


def new_xlsx(sc: scenarios.Scenario, month: str) -> list[bytes]:
    return [fill_xlsx(TEMPLATE_BYTES, s, sc.header, scenarios.TODAY) for s in new_sheets(sc, month)]


def cells(xlsx: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(xlsx)) as z:
        return parse_cells(z.read("xl/worksheets/sheet1.xml"))[1]


def run_original(tmp_path: Path, sc: scenarios.Scenario) -> Original:
    orig = Original(tmp_path, scenarios.TODAY)
    orig.load(sc)
    return orig


def assert_same(orig: bytes | None, new: list[bytes], label: str) -> None:
    assert orig is not None, f"{label}：原版没有生成"
    assert new, f"{label}：新版没有生成"
    diffs = compare_xlsx(orig, new[0])
    assert not diffs, f"{label}：\n" + "\n".join(diffs)


@pytest.mark.parametrize("make", scenarios.ALL, ids=lambda f: f.__name__)
def test_golden(tmp_path, make):
    sc = make()
    orig = run_original(tmp_path, sc)
    for month in sc.months:
        new = new_xlsx(sc, month)
        assert_same(orig.settle(month), new, f"{sc.name} {month}")
        if make is not scenarios.rows_22:
            assert len(new) == 1


@pytest.mark.parametrize("make", scenarios.ALL, ids=lambda f: f.__name__)
def test_boss_equals_original_outside_same_month_empty_trip(make):
    """生产默认 policy="boss" 和原版只在「同月行程本月无记账、过夜 > 0」时不同；黄金场景里没有这种行程，
    所以两个口径的结果必须完全一样（也就间接和原版一致）。"""
    sc = make()
    for month in sc.months:
        assert new_sheets(sc, month, "boss") == new_sheets(sc, month, "original")


def test_cross_month_rows_and_subsidy(tmp_path):
    """跨月行程：出发月补助 `-`，返回月带补贴；返回月无记账时补一行「跨月行程补贴」。"""
    sc = scenarios.cross_month_return_month_empty()
    oct_, nov = cells(new_xlsx(sc, "2026-10")[0]), cells(new_xlsx(sc, "2026-11")[0])
    assert oct_["I4"][1:] == ("inlineStr", None, "-")
    assert oct_["B4"][3] == "10.29-11.3"
    subsidy_rows = [r for r in range(4, 25) if nov.get(f"C{r}", (None, None, None, ""))[3] == "跨月行程补贴"]
    assert len(subsidy_rows) == 1
    r = subsidy_rows[0]
    assert nov[f"I{r}"][3] == 400 and nov[f"D{r}"][3] == 400
    assert [nov[f"{c}{r}"][3] for c in "EFGH"] == ["-"] * 4


def test_three_months_subsidy_only_in_return_month(tmp_path):
    sc = scenarios.three_months()
    got = {m: cells(new_xlsx(sc, m)[0]) for m in sc.months}
    assert got["2026-10"]["I4"][3] == "-" and got["2026-11"]["I4"][3] == "-"
    dec = got["2026-12"]
    row = next(r for r in range(4, 25) if dec[f"C{r}"][3] == "跨月行程补贴")
    assert dec[f"I{row}"][3] == 33 * 80


def test_no_entries_month_original_and_new_both_generate(tmp_path):
    """本月无记账但有跨月补贴：原版服务器版照样生成（D2），新版也出一张。"""
    sc = scenarios.no_entries_only_cross_subsidy()
    orig = run_original(tmp_path, sc)
    assert orig.settle("2026-12") is not None
    assert len(new_xlsx(sc, "2026-12")) == 1


def test_empty_month(tmp_path):
    """本月什么都没有：原版拒绝（该月没有消费记录），新版返回空列表交给调用方提示。"""
    sc = scenarios.multi_day_trip()
    orig = run_original(tmp_path, sc)
    assert orig.settle("2026-08") is None
    assert new_sheets(sc, "2026-08") == []
    assert new_sheets(sc, "2026-08", "boss") == []


def test_kind_switch_changes_invoice_count(tmp_path):
    """附件类型切换后单据张数变化，切换前后都和原版一致。"""
    sc = scenarios.kind_switch()
    orig = run_original(tmp_path, sc)
    before = new_xlsx(sc, "2026-11")
    assert_same(orig.settle("2026-11"), before, "切换前")
    assert cells(before[0])["H2"][3] == "2张"

    orig.set_kind("a1", "other")
    orig.set_kind("a2", "invoice")
    orig.set_kind("a3", "other")
    flip = {"a1": "other", "a2": "invoice", "a3": "other"}
    sc.attachments = [dataclasses.replace(a, kind=flip.get(a.id, a.kind)) for a in sc.attachments]
    after = new_xlsx(sc, "2026-11")
    assert_same(orig.settle("2026-11"), after, "切换后")
    assert cells(after[0])["H2"][3] == "1张"


def test_only_other_vouchers_count_zero():
    sc = scenarios.only_other_vouchers()
    assert cells(new_xlsx(sc, "2026-11")[0])["H2"][3] == "0张"


def test_22_rows_split_into_second_sheet(tmp_path):
    """原版截断到 21 行；新版第一张和原版一致（上面的比对），第 22 行进第二张，张数、合计各算各的。"""
    sc = scenarios.rows_22()
    sheets = new_sheets(sc, "2026-11")
    assert [len(s.rows) for s in sheets] == [21, 1]
    assert [s.filename for s in sheets] == ["科希家报销单_2026-11.xlsx", "科希家报销单_2026-11_2.xlsx"]
    first, second = (cells(x) for x in new_xlsx(sc, "2026-11"))
    assert first["H2"][3] == "21张" and second["H2"][3] == "1张"
    last = sheets[1].rows[0]
    assert second["A4"][3] == "客户22" and second["D25"][3] == last.subtotal
    assert second["A5"][3] == ""  # 第二张只有一行
    for c in (first, second):
        assert c["A2"][3] == "员工姓名：王小明" and c["E2"][3] == "市场部" and c["C2"][3] == "26-12-03"
    # 原版第一张的 H2 也是 21 张（第 22 行的发票不算）
    orig = run_original(tmp_path, sc)
    assert cells(orig.settle("2026-11"))["H2"][3] == "21张"


def test_e15_original_drops_transport_new_keeps_it(tmp_path):
    """模板缺 E15：原版第 12 行的交通费写不进去（D 有、E25 没有），新版补上 E15（s=23，和 E14 一样）。"""
    sc = scenarios.exactly_21_rows()
    orig = cells(run_original(tmp_path, sc).settle("2026-11"))
    new = cells(new_xlsx(sc, "2026-11")[0])
    row12 = new_sheets(sc, "2026-11")[0].rows[11]
    assert row12.transport > 0
    assert "E15" not in orig
    assert new["E15"] == ("23", "n", None, row12.transport)
    assert new["E14"][0] == "23"
    assert new["E25"][3] == sum(r.transport for r in new_sheets(sc, "2026-11")[0].rows)


def test_legacy_xlsx_bytes_unchanged_since_before_pr_t():
    """legacy 排法（一个行程一行）在 PR-T 之后逐字节不变：黄金场景每个月每张报销单（boss、original 两种口径）的
    sha256 等于 PR-T 之前的代码（main f8e5ab1）算出来的（Codex 第 2 轮）。"""
    import hashlib
    import json

    want = json.loads((Path(__file__).parent / "legacy_xlsx_sha256.json").read_text())
    got = {}
    for make in scenarios.ALL:
        sc = make()
        for month in sc.months:
            for pol in ("boss", "original"):
                for sh in build_sheets(month, sc.trips, sc.entries, sc.attachments, policy=pol, layout="legacy"):  # type: ignore[arg-type]
                    key = f"{make.__name__}/{month}/{pol}/{sh.index}"
                    got[key] = hashlib.sha256(fill_xlsx(TEMPLATE_BYTES, sh, sc.header, scenarios.TODAY)).hexdigest()
    assert got == want
