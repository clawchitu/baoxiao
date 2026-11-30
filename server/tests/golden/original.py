"""跑原版：直接导入 reference/v13/server/server.py，用 Flask test client 按它的接口录数据、调 /api/settle。

DB_PATH、UPLOAD_DIR 指到临时目录，TEMPLATE 指到 templates/ 的模板（和原版自带的那份 sha256 相同），
模块里的 datetime.date.today() 冻结到固定日期（C2 填表日期）。
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import itertools
import types
import zipfile
from pathlib import Path

from .scenarios import CATEGORY_FIELDS, Scenario

ROOT = Path(__file__).resolve().parents[3]
SERVER_PY = ROOT / "reference" / "v13" / "server" / "server.py"
TEMPLATE = ROOT / "templates" / "科希家报销单模板.xlsx"

_seq = itertools.count()


def _frozen_datetime(today: dt.date) -> types.SimpleNamespace:
    class FrozenDate(dt.date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)

    return types.SimpleNamespace(date=FrozenDate, datetime=dt.datetime)


class Original:
    def __init__(self, workdir: Path, today: dt.date):
        spec = importlib.util.spec_from_file_location(f"v13_server_{next(_seq)}", SERVER_PY)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.DATA_DIR = str(workdir)
        mod.UPLOAD_DIR = str(workdir / "uploads")
        mod.DB_PATH = str(workdir / "expense.db")
        mod.TEMPLATE = str(TEMPLATE)
        mod.datetime = _frozen_datetime(today)
        mod.init_db()
        self.mod = mod
        self.client = mod.app.test_client()
        self.trip_ids: dict[str, str] = {}
        self.entry_ids: dict[str, str] = {}
        self.att_ids: dict[str, str] = {}

    def _post(self, url: str, **kw) -> dict:
        r = self.client.post(url, **kw)
        assert r.status_code == 200, (url, r.status_code, r.get_data(as_text=True))
        return r.get_json()

    def load(self, sc: Scenario) -> None:
        h = sc.header
        self._post("/api/settings/header", json={"name": h.name, "dept": h.dept, "remark": h.remark})
        for t in sc.trips:
            out = self._post(
                "/api/trips",
                json={"region": t.region, "startDate": t.start_date.isoformat(), "endDate": t.end_date.isoformat()},
            )
            self.trip_ids[t.id] = out["id"]
        for e in sc.entries:  # 场景里的记账已按日期排好（消掉 D1 的行序差异）
            items = [
                {"category": cat, "amount": str(getattr(e, field))}
                for field, cat in CATEGORY_FIELDS
                if getattr(e, field) != 0
            ]
            body = {
                "mode": e.mode,
                "date": e.date.isoformat(),
                "description": e.description,
                "items": items,
            }
            if e.mode == "trip":
                body["tripId"] = self.trip_ids[e.trip_id]
            else:
                body["region"] = e.client
            out = self._post("/api/expenses", json=body)
            self.entry_ids[e.id] = out["records"][0]["id"]  # 附件挂第一条（手机版也是这样）
        for a in sc.attachments:
            out = self._post(
                "/api/invoices/upload",
                data={
                    "expenseId": self.entry_ids[a.entry_id],
                    "kind": a.kind,
                    "files": (io.BytesIO(b"fake-image-" + a.id.encode()), f"{a.id}.jpg"),
                },
                content_type="multipart/form-data",
            )
            self.att_ids[a.id] = out["invoices"][0]["id"]

    def set_kind(self, att_id: str, kind: str) -> None:
        r = self.client.put(f"/api/invoices/{self.att_ids[att_id]}/kind", json={"kind": kind})
        assert r.status_code == 200

    def settle(self, month: str) -> bytes | None:
        """返回报销包里的 xlsx；原版拒绝生成（该月没有消费记录）时返回 None。"""
        r = self.client.get(f"/api/settle?month={month}")
        if r.status_code == 400:
            return None
        assert r.status_code == 200, r.get_data(as_text=True)
        with zipfile.ZipFile(io.BytesIO(r.data)) as z:
            return z.read(f"科希家报销单_{month}.xlsx")
