"""电子发票识别（PR-G，黄总 12/1 反馈）：类别、号码 / 日期 / 金额、二维码核对、OFD、查重、隔离、坏文件。

发票都是合成的（tests/invoice_fixtures.py，虚构数据）。PDF 用到 poppler（pdftotext、pdfimages），CI 和镜像里都装了。
"""

import io
import os
import shutil
import tracemalloc
import uuid
import zipfile
from pathlib import Path

import pytest

from app import invoice
from app.storage.sniff import is_ofd, zip_dir_ok

from .invoice_fixtures import NO, QR_OK, make_ofd, make_pdf
from .ledger_helpers import JPEG, local_entry, upload, uploaded

# 本机没装 poppler 时跳过；CI 上必须跑（server.yml 装了 poppler-utils）
pytestmark = pytest.mark.skipif(shutil.which("pdftotext") is None and not os.environ.get("CI"), reason="没装 poppler")


@pytest.mark.parametrize(
    ("item", "field"),
    [
        ("住宿费", "amt_lodging"),
        ("住宿服务", "amt_lodging"),
        ("餐饮服务", "amt_entertain"),
        ("国内旅客运输服务", "amt_transport"),
        ("客运服务费", "amt_transport"),
        ("机票", "amt_transport"),
        ("火车票", "amt_transport"),
        ("通行费", "amt_transport"),
        ("办公用品", "amt_office"),
        ("文具", "amt_office"),
        ("咨询服务", None),
        (None, None),
    ],
)
def test_category(item, field):
    assert invoice.category_of(item) == field


def test_parse_text_fields():
    text = (
        "发票号码：00011122233344455566\n开票日期：2026年1月5日\n"
        "*经营租赁*通行费  10.00\n价税合计（大写） 壹拾元整 （小写）¥1,010.30"
    )
    p = invoice.parse_text(text)
    assert (p.invoice_no, p.date, p.amount, p.item, p.category) == (
        "00011122233344455566",
        "2026-01-05",
        "1010.30",
        "通行费",
        "amt_transport",
    )
    assert invoice.parse_text("随便一段字").json()["invoice_no"] is None


def test_qr_cross_check():
    text = "合 计 ¥269.01 ¥16.14 （小写）¥285.15"
    base = invoice.Parsed(invoice_no=NO, date="2026-11-23", amount="285.15")
    # 二维码金额是价税合计、或是不含税金额，都算对上
    for amt in ("285.15", "269.01"):
        qr = invoice.parse_qr(f"01,32,,{NO},{amt},20261123,,X")
        p = invoice.cross_check(invoice.Parsed(**base.json()), qr, text)
        assert (p.check, p.mismatch) == ("ok", []), amt
    # 税额、或别的 ¥ 数不算对上（PR #11 Codex 建议 1）
    p = invoice.cross_check(invoice.Parsed(**base.json()), invoice.parse_qr(f"01,32,,{NO},16.14,20261123,,X"), text)
    assert (p.check, p.mismatch) == ("mismatch", ["amount"])
    qr = invoice.parse_qr("01,32,,99999999999999999999,300.00,20261124,,X")
    p = invoice.cross_check(invoice.Parsed(**base.json()), qr, text)
    assert p.check == "mismatch" and p.mismatch == ["invoice_no", "date", "amount"]
    assert invoice.parse_qr("https://example.com") is None
    assert invoice.cross_check(invoice.Parsed(**base.json()), None, text).check == "none"


def _parse(c, data: bytes, name="发票.pdf", **params):
    return c.post("/api/invoices/parse", params={"name": name, **params}, content=data)


def test_parse_pdf_with_qr(user_a):
    r = _parse(user_a.client, make_pdf())
    assert r.status_code == 200, r.text
    js = r.json()
    assert js == {
        "invoice_no": NO,
        "date": "2026-11-23",
        "amount": "285.15",
        "item": "住宿费",
        "category": "amt_lodging",
        "check": "ok",
        "mismatch": [],
        "duplicate": None,
    }


def test_parse_pdf_mismatch_and_no_qr(user_a):
    c = user_a.client
    js = _parse(c, make_pdf(qr=f"01,32,,{NO},300.00,20261123,,X")).json()
    assert js["check"] == "mismatch" and js["mismatch"] == ["amount"] and js["amount"] == "285.15"
    js = _parse(c, make_pdf(qr=None)).json()
    assert js["check"] == "none" and js["amount"] == "285.15" and js["invoice_no"] == NO
    js = _parse(c, make_pdf(qr="不是发票的二维码")).json()
    assert js["check"] == "none" and js["date"] == "2026-11-23"


def test_parse_ofd(user_a):
    js = _parse(user_a.client, make_ofd(), name="全电.ofd").json()
    assert (js["invoice_no"], js["date"], js["amount"], js["category"], js["check"]) == (
        NO,
        "2026-11-23",
        "128.00",
        "amt_entertain",
        "none",
    )


def test_garbage_pdf_and_timeout_empty_not_500(user_a, monkeypatch):
    c = user_a.client
    js = _parse(c, b"%PDF-1.4\nnot really a pdf\n%%EOF").json()
    assert js["invoice_no"] is None and js["amount"] is None and js["check"] == "none"
    # 子进程超时：当作读不出
    monkeypatch.setattr(invoice, "TIMEOUT", 0.000001)
    js = _parse(c, make_pdf()).json()
    assert js["invoice_no"] is None and js["check"] == "none"
    # 图片不识别
    assert _parse(c, JPEG, name="a.jpg").status_code == 415


def test_duplicate_and_isolation(user_a, user_b):
    a, b = user_a.client, user_b.client
    e = local_entry(a, client="甲公司", date="2026-11-23")
    att = uploaded(a, e["id"], make_pdf(), name="发票.pdf", content_type="application/pdf")
    js = _parse(a, make_pdf()).json()
    assert js["duplicate"] == {"entry_id": e["id"], "date": "2026-11-23", "client": "甲公司", "region": None}
    # 编辑时选了就传：把这张自己排除，不算重复
    assert _parse(a, make_pdf(), exclude=att["id"]).json()["duplicate"] is None
    # 乙只查自己的
    assert _parse(b, make_pdf()).json()["duplicate"] is None
    # OFD 上传也存号码
    e2 = local_entry(a, client="乙公司", date="2026-11-24")
    upload(a, e2["id"], make_ofd(no="55555555555555555555"), name="x.ofd", content_type="application/ofd")
    dup = _parse(a, make_ofd(no="55555555555555555555"), name="y.ofd").json()["duplicate"]
    assert dup["entry_id"] == e2["id"]
    assert _parse(a, make_pdf(), exclude=str(uuid.uuid4()))  # 不相干的 exclude 不影响


def test_synthetic_fixture_file_matches_builder():
    """镜像自检用的 tests/fixtures/invoice_synthetic.pdf 就是 make_pdf() 的输出。"""
    from pathlib import Path

    assert (Path(__file__).parent / "fixtures" / "invoice_synthetic.pdf").read_bytes() == make_pdf()
    assert QR_OK.split(",")[3] == NO


def _many_entries_zip(n: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("OFD.xml", b"<ofd:OFD/>")
        for i in range(n):
            zf.writestr(f"{i}", b"")
    return buf.getvalue()


def test_many_entry_ofd_rejected_with_bounded_memory(user_a, tmp_path):
    """条目很多的 ZIP 冒充 OFD（PR #11 Opus 必须修）：不交给 zipfile，上传 415、识别给空结果，内存不涨。"""
    data = _many_entries_zip(20_000)
    path = tmp_path / "bomb.ofd"
    path.write_bytes(data)
    tracemalloc.start()
    try:
        assert not is_ofd(path) and invoice.ofd_text(path) == ""
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 1024 * 1024, peak
    small = tmp_path / "ok.ofd"
    small.write_bytes(make_ofd())
    assert zip_dir_ok(small) and is_ofd(small)

    c = user_a.client
    e = local_entry(c)
    r = upload(c, e["id"], _many_entries_zip(1001), name="x.ofd", content_type="application/ofd")
    assert r.status_code == 415
    assert _parse(c, data, name="x.ofd").status_code == 415


def test_zip64_ofd_rejected(tmp_path):
    """带 ZIP64 定位记录的包一律不收（PR #11 Codex 第 2 轮必须修）：不同 Python 版本的 zipfile 读哪条 ZIP64 记录不一样，
    我们核对的可能不是它用的那条。正常 OFD 不受影响。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", allowZip64=True) as zf:
        zf.writestr("OFD.xml", "<ofd/>")
        zf.comment = b""
    raw = bytearray(buf.getvalue())
    eocd = raw.rfind(b"PK\x05\x06")
    # 在 EOCD 前插一条 ZIP64 定位记录（内容随意），模拟 ZIP64 包
    raw[eocd:eocd] = b"PK\x06\x07" + b"\x00" * 16
    path = tmp_path / "z64.ofd"
    path.write_bytes(bytes(raw))
    assert not zip_dir_ok(path) and not is_ofd(path)
    ok = tmp_path / "ok.ofd"
    ok.write_bytes(make_ofd())
    assert zip_dir_ok(ok) and is_ofd(ok)


def test_zip64_locator_outside_tail_rejected(tmp_path):
    """EOCD 带接近 64 KB 的注释时，ZIP64 定位记录落在预检读的文件尾之外，也要认出来（PR #11 Codex 第 3 轮）。"""
    import io
    import zipfile

    for comment_len in (65_516, 65_530, 65_535):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("OFD.xml", "<ofd/>")
            zf.comment = b"x" * comment_len
        raw = bytearray(buf.getvalue())
        eocd = raw.rfind(b"PK\x05\x06", 0, len(raw) - comment_len)
        raw[eocd:eocd] = b"PK\x06\x07" + b"\x00" * 16
        path = tmp_path / f"z64-{comment_len}.ofd"
        path.write_bytes(bytes(raw))
        assert not zip_dir_ok(path), comment_len


def test_real_lodging_invoice(tmp_path):
    """真实的数电普票（住宿，价税合计 285.15，不含税 269.01，2026-11-23）：负责人同意原件入库当夹具。
    文字层和二维码都要读对，二维码金额是价税合计，核对通过。"""
    path = Path(__file__).parent / "fixtures" / "invoice_real_lodging.pdf"
    p = invoice.parse_file(path, "pdf", tmp_path)
    assert p.amount == "285.15"
    assert p.date == "2026-11-23"
    assert p.category == "amt_lodging"
    assert p.invoice_no == "26322000009714071326"
    assert p.check == "ok" and p.mismatch == []
