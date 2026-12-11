"""行程的选填「摘要」（PR-U，黄总 12/11，迁移 0006）：新建、改行程时可填；填了写在导出表这个行程第一行的摘要格，
不填空着。只含补贴的行填了用它代替默认字样。legacy 排法不受影响。"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import uuid
import zipfile
from decimal import Decimal as D

import pytest
from alembic import command

from app import db
from app.cli import alembic_config
from app.rules import CROSS_MONTH_SUMMARY, SAME_MONTH_SUMMARY, Entry, Trip, build_rows, row_lines
from tests.golden.compare import parse_cells

from .conftest import truncate_all
from .ledger_helpers import new_trip, trip_entry
from .test_settle import MONTH, download, generated, set_header
from .test_summary_lines import T0, changsha, rows_of, sheet_xml

# ---------------------------------------------------------------------------
# 规则


def with_summary(t: Trip, text: str) -> Trip:
    return dataclasses.replace(t, summary=text)


def test_trip_summary_trimmed():
    t, _ = changsha()
    assert t.summary == ""
    assert with_summary(t, "  设备安装调试 ").summary == "设备安装调试"


def test_lines_head_shows_trip_summary():
    t, entries = changsha()
    [r] = rows_of(with_summary(t, "设备安装调试"), entries)
    lines = row_lines(r, "lines")
    assert [x.summary for x in lines] == ["设备安装调试", "12.8 打车", "12.8 打车", "12.9 客户餐", "12.10 售后"]
    # 金额、日期不受影响
    [r0] = rows_of(t, entries)
    assert [(x.amounts, x.date_text) for x in lines] == [(x.amounts, x.date_text) for x in row_lines(r0, "lines")]
    assert row_lines(r0, "lines")[0].summary == ""


def test_lines_head_trip_summary_without_details():
    t, entries = changsha()
    entries = [x for x in entries if not x.description]
    [r] = rows_of(with_summary(t, "设备安装调试"), entries)
    assert [(x.summary, x.amounts) for x in row_lines(r, "lines")] == [("设备安装调试", r.amounts)]


def test_legacy_and_merged_ignore_trip_summary():
    t, entries = changsha()
    [r0] = rows_of(t, entries)
    [r1] = rows_of(with_summary(t, "设备安装调试"), entries)
    for layout in ("legacy", "merged"):
        assert row_lines(r1, layout) == row_lines(r0, layout)


@pytest.mark.parametrize(
    ("start", "default"),
    [(dt.date(2026, 12, 8), SAME_MONTH_SUMMARY), (dt.date(2026, 11, 28), CROSS_MONTH_SUMMARY)],
)
def test_subsidy_only_row_uses_trip_summary(start, default):
    t = Trip("t1", "长沙", start, dt.date(2026, 12, 11), T0)
    [r0] = build_rows("2026-12", [t], [], [])
    [r1] = build_rows("2026-12", [with_summary(t, "设备安装调试")], [], [])
    assert r0.kind == r1.kind == "subsidy_only"
    for layout in ("merged", "lines"):
        assert [(x.summary, x.amounts) for x in row_lines(r0, layout)] == [(default, r0.amounts)]
        assert [(x.summary, x.amounts) for x in row_lines(r1, layout)] == [("设备安装调试", r1.amounts)]
    assert row_lines(r1, "legacy") == row_lines(r0, "legacy")


def test_local_rows_unaffected():
    t, _ = changsha()
    local = Entry("e1", "local", dt.date(2026, 12, 3), T0, client="客户丙", amt_entertain=D("40"), description="接待")
    rows = build_rows("2026-12", [with_summary(t, "设备安装调试")], [local], [])
    [lr] = [r for r in rows if r.kind == "local"]
    assert lr.trip_summary == "" and [x.summary for x in row_lines(lr, "lines")] == ["接待"]


def test_xlsx_head_cell():
    t, entries = changsha()
    _, cells = parse_cells(sheet_xml("lines", with_summary(t, "设备安装调试"), entries))
    assert tuple(cells[f"{c}4"][3] for c in "ABCDEFGHI") == (
        "长沙",
        "12.8-12.11",
        "设备安装调试",
        D("1393"),
        D("553"),
        D("600"),
        "-",
        "-",
        D("240"),
    )
    assert cells["C5"][3] == "12.8 打车" and cells["D25"][3] == D("1879.5")


# ---------------------------------------------------------------------------
# 接口


def test_create_with_and_without_summary(user_a):
    c = user_a.client
    assert new_trip(c)["summary"] == ""
    r = c.post(
        "/api/trips",
        json={"id": str(uuid.uuid4()), "region": "长沙", "start_date": "2026-11-10", "summary": "  设备安装调试 "},
    )
    assert r.status_code == 201 and r.json()["summary"] == "设备安装调试"
    assert c.get(f"/api/trips/{r.json()['id']}").json()["trip"]["summary"] == "设备安装调试"
    assert any(x["summary"] == "设备安装调试" for x in c.get("/api/trips").json()["trips"])


def test_put_without_summary_keeps_it(user_a):
    c = user_a.client
    t = new_trip(c)
    body = {"region": t["region"], "start_date": t["start_date"], "end_date": t["end_date"]}
    assert c.put(f"/api/trips/{t['id']}", json={**body, "summary": "设备安装调试"}).json()["summary"] == "设备安装调试"
    # 旧页面（不带摘要）改日期：摘要不变
    r = c.put(f"/api/trips/{t['id']}", json={**body, "end_date": "2026-11-14"})
    assert r.status_code == 200 and r.json()["summary"] == "设备安装调试" and r.json()["end_date"] == "2026-11-14"
    # 带空的 = 清掉
    assert c.put(f"/api/trips/{t['id']}", json={**body, "summary": "  "}).json()["summary"] == ""


@pytest.mark.parametrize("bad", ["字" * 101, "a\x00b"])
def test_summary_rejected(user_a, bad):
    c = user_a.client
    t = new_trip(c)
    r = c.put(f"/api/trips/{t['id']}", json={"region": t["region"], "start_date": t["start_date"], "summary": bad})
    assert r.status_code == 422
    r = c.post(
        "/api/trips", json={"id": str(uuid.uuid4()), "region": "长沙", "start_date": "2026-11-10", "summary": bad}
    )
    assert r.status_code == 422


def test_summary_limit_100(user_a):
    c = user_a.client
    t = new_trip(c)
    r = c.put(f"/api/trips/{t['id']}", json={"region": "南京", "start_date": t["start_date"], "summary": "字" * 100})
    assert r.status_code == 200 and len(r.json()["summary"]) == 100


def test_export_preview_and_changed(user_a):
    """填摘要：预览第一行、导出 C4 都是它；已生成的存档显示「有改动」，清掉后又和存档一致（没填时不算进 data_hash）。"""
    c = user_a.client
    set_header(c)
    t = new_trip(c)
    trip_entry(c, t["id"], amt_transport="553")
    trip_entry(c, t["id"], amt_transport="46.5", description="打车")
    body = {"region": t["region"], "start_date": t["start_date"], "end_date": t["end_date"]}
    s = generated(c)
    [row] = [r for r in c.get(f"/api/settle/{MONTH}/preview").json()["rows"] if r["kind"] == "trip"]
    assert row["summary_lines"] == ["", "11.11 打车"]

    assert c.put(f"/api/trips/{t['id']}", json={**body, "summary": "设备安装调试"}).status_code == 200
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is True
    [row] = [r for r in c.get(f"/api/settle/{MONTH}/preview").json()["rows"] if r["kind"] == "trip"]
    assert row["summary_lines"] == ["设备安装调试", "11.11 打车"]
    s2 = generated(c)
    with zipfile.ZipFile(io.BytesIO(download(c, s2["id"], "xlsx").content)) as z:
        _, cells = parse_cells(z.read("xl/worksheets/sheet1.xml"))
    assert cells["C4"][3] == "设备安装调试" and cells["C5"][3] == "11.11 打车"

    assert c.put(f"/api/trips/{t['id']}", json={**body, "summary": ""}).status_code == 200
    assert c.get(f"/api/settlements/{s['id']}").json()["changed"] is False
    assert c.get(f"/api/settlements/{s2['id']}").json()["changed"] is True


def test_0006_downgrade_and_upgrade(user_a):
    c = user_a.client
    t = c.post(
        "/api/trips", json={"id": str(uuid.uuid4()), "region": "长沙", "start_date": "2026-11-10", "summary": "调试"}
    ).json()
    command.downgrade(alembic_config(), "0005")
    with db.engine().connect() as conn:
        cols = {x["name"] for x in conn.dialect.get_columns(conn, "trips")}
    assert "summary" not in cols
    command.upgrade(alembic_config(), "head")
    assert c.get(f"/api/trips/{t['id']}").json()["trip"]["summary"] == ""
    truncate_all()
