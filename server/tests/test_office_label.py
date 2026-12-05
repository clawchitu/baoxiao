"""「办公费」那一列按结算月改名（PR-O，迁移 0005）：改名接口的校验和隔离、预览带名字、导出表头、存档快照、data_hash。

黄总把「办公费」那列当杂项列，每个月按实际情况改名（比如快递费）。只改显示名，类别、金额、识别都不动。
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile

import pytest
from alembic import command

from app import db
from app.cli import alembic_config
from app.export import templates
from app.export.xlsx import fill_xlsx
from app.rules.models import Header, Sheet

from .conftest import truncate_all
from .ledger_helpers import local_entry
from .test_settle import MONTH, download, generated, set_header

OTHER = "2026-10"


def put(c, label, month=MONTH, **kw):
    return c.put(f"/api/settle/{month}/office-label", json={"label": label}, **kw)


def preview_label(c, month=MONTH) -> str:
    return c.get(f"/api/settle/{month}/preview").json()["office_label"]


def h3(xlsx: bytes) -> str:
    sheet = zipfile.ZipFile(io.BytesIO(xlsx)).read("xl/worksheets/sheet1.xml").decode()
    start = sheet.index('<c r="H3"')
    return sheet[start : sheet.index("</c>", start) + 4]


def test_put_defaults_trims_and_only_this_month(user_a):
    c = user_a.client
    assert preview_label(c) == "办公费"
    r = put(c, "  快递费 ")
    assert r.status_code == 200 and r.json() == {"month": MONTH, "office_label": "快递费"}
    assert preview_label(c) == "快递费"
    assert preview_label(c, OTHER) == "办公费"  # 别的月份不受影响
    # 清空、或填回「办公费」= 默认，库里不留行
    for back in ("", "   ", "办公费"):
        assert put(c, "快递费").status_code == 200
        assert put(c, back).json()["office_label"] == "办公费"
        assert preview_label(c) == "办公费"
    with db.engine().connect() as conn:
        assert conn.execute(db.month_labels.select()).all() == []


@pytest.mark.parametrize(
    "label",
    [
        "一二三四五六七八九",
        "快递\n费",
        "快递\t费",
        "快​递",
        "交通费",
        "住宿费",
        "招待费",
        "出差补助",
        "小计",
        "合计",
        "摘要",
        "地区",
        "日期",
    ],
)
def test_put_rejects_bad_labels(user_a, label):
    c = user_a.client
    r = put(c, label)
    assert r.status_code == 422 and r.json()["fields"] == ["label"], r.text
    assert preview_label(c) == "办公费"


def test_put_eight_chars_ok_bad_month_and_csrf(user_a):
    c = user_a.client
    assert put(c, "一二三四五六七八").json()["office_label"] == "一二三四五六七八"
    assert put(c, "快递费", month="2026-13").status_code == 422
    r = c.put(f"/api/settle/{MONTH}/office-label", json={"label": "快递费"}, headers={"X-Requested-With": ""})
    assert r.status_code == 403 and r.json()["error"] == "csrf"
    assert preview_label(c) == "一二三四五六七八"


def test_each_user_has_own_label(user_a, user_b):
    assert put(user_b.client, "运费").status_code == 200
    assert preview_label(user_a.client) == "办公费"
    assert put(user_a.client, "快递费").status_code == 200
    assert preview_label(user_b.client) == "运费"


def test_export_header_default_is_byte_identical_and_renamed_changes_only_h3():
    sheet = Sheet(month=MONTH, index=1, rows=())
    tpl = templates.xlsx_template()
    today = dt.date(2026, 12, 5)
    plain = fill_xlsx(tpl, sheet, Header("测试甲", "测试部"), today)
    # 没改名：和改名功能之前的输出逐字节一致（None 和「办公费」一样）
    assert fill_xlsx(tpl, sheet, Header("测试甲", "测试部", office_label="办公费"), today) == plain
    assert "&#21150;&#20844;&#36153;" in h3(plain)  # 模板原样的「办公费」
    renamed = fill_xlsx(tpl, sheet, Header("测试甲", "测试部", office_label="快递费"), today)
    assert "快递费" in h3(renamed) or "&#24555;&#36882;&#36153;" in h3(renamed)
    assert 's="10"' in h3(renamed)  # 样式号不变
    a = zipfile.ZipFile(io.BytesIO(plain))
    b = zipfile.ZipFile(io.BytesIO(renamed))
    assert [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/worksheets/sheet1.xml"]
    sa, sb = a.read("xl/worksheets/sheet1.xml").decode(), b.read("xl/worksheets/sheet1.xml").decode()
    assert sa.replace(h3(plain), "") == sb.replace(h3(renamed), "")


def test_archive_snapshot_hash_and_old_download(user_a):
    c = user_a.client
    set_header(c)
    local_entry(c, amt_office="12.00")
    v1 = generated(c)
    assert v1["header"]["office_label"] == "办公费"
    old_xlsx = download(c, v1["id"], "xlsx").content
    assert "&#21150;&#20844;&#36153;" in h3(old_xlsx)

    # 改名：存档后有改动；旧存档的快照和下载不变
    assert put(c, "快递费").status_code == 200
    assert c.get(f"/api/settlements/{v1['id']}").json()["changed"] is True
    assert c.get(f"/api/settlements/{v1['id']}").json()["header"]["office_label"] == "办公费"
    assert download(c, v1["id"], "xlsx").content == old_xlsx

    v2 = generated(c)
    assert v2["header"]["office_label"] == "快递费" and v2["changed"] is False
    new_xlsx = download(c, v2["id"], "xlsx").content
    assert "办公费" not in h3(new_xlsx) and "&#21150;&#20844;&#36153;" not in h3(new_xlsx)
    assert c.get(f"/api/settlements/{v1['id']}").json()["header"]["office_label"] == "办公费"

    # 改回默认：hash 回到没改名时的值（没改名的月份 hash 和升级前一样，旧存档不会都亮「有改动」）
    assert put(c, "").status_code == 200
    assert c.get(f"/api/settlements/{v1['id']}").json()["changed"] is False
    assert c.get(f"/api/settlements/{v2['id']}").json()["changed"] is True


def test_0005_downgrade_and_upgrade(user_a):
    assert put(user_a.client, "快递费").status_code == 200
    command.downgrade(alembic_config(), "0004")
    with db.engine().connect() as conn:
        tables = set(conn.dialect.get_table_names(conn))
    assert "month_labels" not in tables
    command.upgrade(alembic_config(), "head")
    with db.engine().connect() as conn:
        assert "month_labels" in set(conn.dialect.get_table_names(conn))
        assert conn.execute(db.month_labels.select()).all() == []
    truncate_all()
