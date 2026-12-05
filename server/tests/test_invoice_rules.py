"""发票通用识别规则（PR-M，黄总 12/1 10:54：不按票种写模板）。

- 构造的票（tests/invoice_fixtures.py，虚构数据）：数电专票、旧版电子普票（二维码是不含税）、扫描件、行程单、
  铁路客票、多张票合在一个 PDF、大写金额、二维码格式。
- 三张真票（已脱敏，tests/fixtures/redact_real.py 生成，验证方法见该脚本说明）：住宿、航空行程单、携程代订机票。
"""

import os
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from app import invoice

from .invoice_fixtures import itinerary_lines, make_pdf, rail_lines, to_daxie

pytestmark = pytest.mark.skipif(shutil.which("pdftotext") is None and not os.environ.get("CI"), reason="没装 poppler")

FIXTURES = Path(__file__).parent / "fixtures"
NO2 = "24442000000012345678"


def _pdf(tmp_path: Path, data: bytes) -> invoice.Parsed:
    path = tmp_path / "f.pdf"
    path.write_bytes(data)
    return invoice.parse_file(path, "pdf", tmp_path)


# ---------------------------------------------------------------------------
# 真票（已脱敏）


def test_real_lodging(tmp_path):
    """数电普票（住宿）：二维码金额 = 价税合计 285.15（税额 16.14，不含税 269.01），三个来源一致。"""
    p = invoice.parse_file(FIXTURES / "invoice_real_lodging.pdf", "pdf", tmp_path)
    assert (p.amount, p.date, p.category) == ("285.15", "2026-11-23", "amt_lodging")
    assert p.invoice_no == "26322000009714071326"
    assert (p.check, p.mismatch, p.multi) == ("ok", [], False)


def test_real_airline_itinerary(tmp_path):
    """航空运输电子客票行程单：金额是「合计」780.00，不是票价 587.16、税额 60.27；日期取乘机日期，不是填开日期。"""
    p = invoice.parse_file(FIXTURES / "invoice_real_airline.pdf", "pdf", tmp_path)
    assert (p.amount, p.date, p.category) == ("780.00", "2026-11-04", "amt_transport")
    assert p.invoice_no == "26338891111091865097"
    assert (p.check, p.mismatch) == ("ok", [])


def test_real_ctrip_ticket(tmp_path):
    """携程代订机票（数电普票，项目名下多一行「产品」，单价是长小数）：777.00 / 开票日期 / 交通。"""
    p = invoice.parse_file(FIXTURES / "invoice_real_ctrip.pdf", "pdf", tmp_path)
    assert (p.amount, p.date, p.category) == ("777.00", "2026-11-18", "amt_transport")
    assert p.invoice_no == "26317000004206156061"
    assert (p.item, p.check, p.mismatch) == ("代订机票", "ok", [])


# ---------------------------------------------------------------------------
# 构造的票：先补的四类


def test_special_vat_invoice_with_tax_fills_total(tmp_path):
    """数电专票，税额不为 0：二维码是价税合计，填价税合计（不是不含税金额）。"""
    data = make_pdf(
        no=NO2,
        date="2026年11月20日",
        item="*现代服务*会议服务费",
        subtotal="1886.79",
        tax="113.21",
        total="2000.00",
        qr=f"01,20,,{NO2},2000.00,20261120,,AB12",
    )
    p = _pdf(tmp_path, data)
    assert (p.amount, p.check, p.mismatch, p.invoice_no) == ("2000.00", "ok", [], NO2)


OLD_QR = "01,10,044001900111,12345678,269.01,20261123,12345678901234567890,ABCD"


def test_old_invoice_pretax_qr_never_filled_as_amount(tmp_path):
    """旧版电子普票：二维码金额是不含税 269.01。大写和小写一致 → 填价税合计 285.15，不红框；
    没有大写（只剩小写一个来源）→ 不填，也不能填成 269.01；扫描件（没文字层，只有二维码）→ 不填。"""
    p = _pdf(tmp_path, make_pdf(no="12345678", qr=OLD_QR))
    assert (p.amount, p.check, p.mismatch, p.invoice_no) == ("285.15", "ok", [], "12345678")
    p = _pdf(tmp_path, make_pdf(no="12345678", daxie=None, qr=OLD_QR))
    assert p.amount is None and p.mismatch == []
    p = _pdf(tmp_path, make_pdf(lines=[], qr=OLD_QR))
    assert p.amount is None and p.invoice_no == "12345678" and p.date == "2026-11-23"


def test_itinerary_total_not_fare(tmp_path):
    """机票行程单：780.00 是合计，票价 587.16 / 燃油 82.57 / 税额 60.27 都不是；多段取第一段日期。"""
    no = "26330000000000000001"
    rows = itinerary_lines(
        no=no,
        fare="587.16",
        fuel="82.57",
        tax="60.27",
        fund="50.00",
        total="780.00",
        flight_date="2026年11月04日",
        issue_date="2026年11月18日",
        legs=2,
    )
    p = _pdf(tmp_path, make_pdf(lines=rows, qr=f"01,61,,{no},780.00,20261118,,0001"))
    assert (p.amount, p.date, p.category, p.check) == ("780.00", "2026-11-04", "amt_transport", "ok")
    # 没有二维码：合计只有一个来源（行程单没有大写），不填，日期照样填
    p = _pdf(tmp_path, make_pdf(lines=rows, qr=None))
    assert p.amount is None and p.date == "2026-11-04"


def test_merged_pdf_with_two_invoices_fills_nothing(tmp_path):
    """两张票合在一个 PDF：不填任何东西，multi=True（前端提示拆开再传）。上传时也不存号码。"""
    from .invoice_fixtures import e2e_fixtures

    p = _pdf(tmp_path, e2e_fixtures()["invoice_synth_multi.pdf"])
    assert p.multi and (p.amount, p.date, p.invoice_no, p.category) == (None, None, None, None)
    path = tmp_path / "m.pdf"
    path.write_bytes(e2e_fixtures()["invoice_synth_multi.pdf"])
    assert invoice.parse_file(path, "pdf", tmp_path, with_qr=False).invoice_no is None
    # 文字里两个发票号码（二维码只读到一个）也算多张
    text = "发票号码：11111111111111111111 贰佰圆整（小写）¥200.00\n发票号码：22222222222222222222"
    assert invoice.parse_text(text).multi


# ---------------------------------------------------------------------------
# 其次


def test_rail_ticket_fare_and_ride_date(tmp_path):
    no = "26510000000000000002"
    rows = rail_lines(no=no, fare="265.00", ride_date="2026年11月04日", issue_date="2026年11月06日")
    p = _pdf(tmp_path, make_pdf(lines=rows, qr=f"01,51,,{no},265.00,20261106,,0002"))
    assert (p.amount, p.date, p.category, p.check, p.mismatch) == ("265.00", "2026-11-04", "amt_transport", "ok", [])


def test_rail_ticket_gb1_font_needs_poppler_data(tmp_path):
    """PR-R：12306 的电子客票中文字体不嵌入、没有 ToUnicode（UniGB-UCS2-H / Adobe-GB1）。
    pdftotext 要有 poppler-data 才读得出中文；没有的话只剩二维码，金额、类别都空，日期变成开票日。"""
    path = FIXTURES / "invoice_synth_rail_gb1.pdf"
    text, _ = invoice.pdf_text(path, tmp_path)
    assert "铁路电子客票" in text and "票价" in text, "pdftotext 读不出中文：装 poppler-data（Dockerfile、server.yml）"
    p = invoice.parse_file(path, "pdf", tmp_path)
    got = (p.invoice_no, p.amount, p.date, p.category, p.check, p.mismatch)
    assert got == ("44444444444444444444", "502.00", "2026-10-30", "amt_transport", "ok", [])


DAXIE_502 = "价税合计（大写）伍佰零贰圆整"


@pytest.mark.parametrize("fee", ["退票费", "改签费", "退票手续费", "变更手续费"])
@pytest.mark.parametrize(
    ("case", "fare", "extra", "qr_amount"),
    [
        # PR #22 Codex 复现：原票价的大写和小写对得上，二维码是手续费——不能取两处一致的 502.00
        ("原票价大写小写一致", None, ("原票价:￥502.00", DAXIE_502), "25.50"),
        # PR #22 Opus：二维码里写的也是原票价，两处一致
        ("二维码等于原票价", "502.00", (), "502.00"),
        ("没有二维码", "502.00", (DAXIE_502,), None),
        ("只有手续费", None, (), "25.50"),
    ],
)
def test_rail_refund_or_change_fee_amount_left_empty(tmp_path, fee, case, fare, extra, qr_amount):
    """PR-R：铁路客票上有「退票费」「改签费」「手续费」（手续费票）：金额一律不填（reason=rail_fee），类别照旧是交通。"""
    no = "55555555555555555555"
    rows = rail_lines(
        no=no,
        fare=fare or "0.00",
        ride_date="2026年10月30日",
        issue_date="2026年10月31日",
        extra=(*extra, f"{fee}:￥25.50"),
    )
    if fare is None:
        rows = [r for r in rows if not r[2].startswith("票价")]
    qr = f"01,51,,{no},{qr_amount},20261031,,AB12" if qr_amount else None
    p = _pdf(tmp_path, make_pdf(lines=rows, qr=qr, gb1=True))
    assert (p.amount, p.category, p.date, p.reason) == (None, "amt_transport", "2026-10-30", "rail_fee"), case


def test_rail_fee_rule_any_position_on_any_invoice():
    """手续费票：全文（去空白）有「铁路电子客票」又有「退票费」「改签费」「手续费」之一，金额一律留空、reason=rail_fee，
    不看标题位置、不看票种——宁可留空让人自己填，不多报（PR #22 Codex 第 4 轮）。「始发改签」不算。"""
    rail = "电子发票（铁路电子客票）\n发票号码:55555555555555555555\n票价:￥502.00\n" + DAXIE_502
    assert invoice.parse_text(rail + "\n电子客票号:0000 始发改签").amount == "502.00"
    assert invoice.parse_text(rail + "\n退票费:￥25.50").amount is None
    assert invoice.parse_text(rail + "\n改签费:￥25.50").amount is None
    assert invoice.parse_text(rail + "\n退票手续费:￥25.50").reason == "rail_fee"
    # 标题中间被拆开的空白也认
    assert invoice.parse_text(rail.replace("铁路电子客票", "铁路 电子\n客票") + "\n退票费:￥25.50").reason == "rail_fee"
    # 普通发票、项目名里没有「铁路电子客票」：照常填
    general = "电子发票（普通发票）\n*运输服务*退票费\n价税合计（大写）贰拾伍圆伍角（小写）¥25.50"
    p = invoice.parse_text(general)
    assert (p.amount, p.reason, p.category) == ("25.50", None, "amt_transport")
    # 普通发票、项目名里有「铁路电子客票退票费」或整个标题（Codex 第 2、3 轮的复现）：也留空——宁可留空，不多报
    for item in ("*运输服务*铁路电子客票退票费", "*运输服务*电子发票（铁路 电子客票）退票费"):
        general = f"电子发票（普通发票）\n{item}\n价税合计（大写）贰拾伍圆伍角（小写）¥25.50"
        p = invoice.parse_text(general)
        assert (p.amount, p.reason, p.category) == (None, "rail_fee", "amt_transport"), item
    # PR #22 Codex 第 4 轮复现：铁路标题排在 60 个字以后（票种认成普通），有退票费，大写金额和二维码都是 502：留空
    no = "55555555555555555555"
    late = (
        f"发票号码：{no}\n"
        + "购买方名称：测试购买方有限公司" * 4
        + "\n电子发票（铁路电子客票）\n退票费:￥25.50\n"
        + DAXIE_502
    )
    f = invoice.text_facts(late)
    assert (f.kind, f.fee) == ("general", True)
    qr = invoice.parse_qr(f"01,51,,{no},502.00,20261031,,AB12")
    p = invoice.decide(f, [qr])
    assert (p.amount, p.reason) == (None, "rail_fee")


def test_only_one_source_not_filled(tmp_path):
    """只有一个金额来源 → 不填：只读到二维码（没文字层）；只有小写（没大写、没二维码）。"""
    p = _pdf(tmp_path, make_pdf(lines=[]))
    assert p.amount is None and p.invoice_no is not None
    p = invoice.parse_text("发票号码：11111111111111111111\n价税合计（小写）¥200.00")
    assert p.amount is None and p.mismatch == []


@pytest.mark.parametrize(
    "amount", ["0.50", "10.00", "100.05", "123.45", "285.15", "1010.30", "10086.50", "20000.00", "1234567.89"]
)
def test_daxie_round_trip(amount):
    assert invoice.daxie_amounts(to_daxie(amount)) == [Decimal(amount)]


def test_daxie_with_jiao_fen_agrees_or_not():
    ok = invoice.parse_text("价税合计（大写）⊗壹佰贰拾叁圆肆角伍分 （小写）¥123.45")
    assert (ok.amount, ok.mismatch) == ("123.45", [])
    bad = invoice.parse_text("价税合计（大写）⊗壹佰贰拾叁圆肆角 （小写）¥123.45")
    assert (bad.amount, bad.check, bad.mismatch) == (None, "mismatch", ["amount"])
    # 「万元」这类字眼不当大写金额
    assert invoice.daxie_amounts("注册资本伍拾万元") == []


@pytest.mark.parametrize(
    "raw",
    [
        f"02,32,,{NO2},100.00,20261120,,X",  # 首段不是 01
        f"01,32,,{NO2[:-1]},100.00,20261120,,X",  # 号码 19 位
        f"01,32,,{NO2},100,20261120,,X",  # 金额不是两位小数
        f"01,32,,{NO2},0.00,20261120,,X",  # 金额不是正数
        f"01,32,,{NO2},100.00,20261340,,X",  # 日期不合法
        f"01,32,,{NO2},100.00,20261120",  # 段数不够
        "01,10,0440019001,1234567,100.00,20261120,X,Y",  # 旧版号码不是 8 位
        "https://example.com/?a=1,2,3,4,5,6,7",
    ],
)
def test_bad_qr_treated_as_unread(raw):
    assert invoice.parse_qr(raw) is None


def test_bad_qr_does_not_count_as_source(tmp_path):
    p = _pdf(tmp_path, make_pdf(daxie=None, qr=f"01,32,,{NO2},285.15,20261399,,X"))
    assert p.amount is None and p.check == "none"


def test_category_from_item_not_seller():
    """销售方是酒店、项目是 *餐饮服务* → 招待；简称优先于后面的名称；认不出留空（前端记办公费）。"""
    text = "销 名称：测试大酒店有限公司\n*餐饮服务*餐费 100.00\n壹佰圆整（小写）¥100.00"
    assert invoice.parse_text(text).category == "amt_entertain"
    assert invoice.parse_text("*经纪代理服务*代订住宿 300.00").category == "amt_lodging"
    assert invoice.parse_text("*运输服务*客运服务费").category == "amt_transport"
    assert invoice.parse_text("*现代服务*咨询费").category is None
    # 认不出类别照样填金额
    p = invoice.parse_text("*现代服务*咨询费\n壹佰圆整（小写）¥100.00")
    assert (p.category, p.amount) == (None, "100.00")


def test_ofd_needs_daxie_and_total():
    """OFD 没有二维码：大写和小写两处一致才填。"""
    from .invoice_fixtures import make_ofd

    assert invoice.parse_text(_ofd_text(make_ofd())).amount == "128.00"
    assert invoice.parse_text(_ofd_text(make_ofd(daxie=None))).amount is None


def _ofd_text(data: bytes) -> str:
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".ofd") as f:
        f.write(data)
        f.flush()
        return invoice.ofd_text(Path(f.name))


def test_itinerary_header_and_values_on_separate_lines():
    """表头「… 合计」和下一行数值之间换行：不能把下一行第一个数（票价）当合计，也不能当成多张票（PR-M 自审建议 1）。"""
    no = "26330000000000000001"
    text = (
        f"电子发票（航空运输电子客票行程单）\n发票号码: {no}\n"
        "  票价 燃油附加费 增值税税率 增值税税额 民航发展基金 其他税费 合计\n"
        "   CNY 587.16 CNY 82.57 9% CNY 60.27 CNY 50.00 CNY 0.00 CNY 780.00\n"
    )
    f = invoice.text_facts(text)
    assert f.totals == [Decimal("780.00")]
    p = invoice.decide(f, [invoice.parse_qr(f"01,61,,{no},780.00,20261118,,0001")])
    assert (p.amount, p.multi, p.mismatch) == ("780.00", False, [])


def test_same_source_two_values_not_filled_not_multi():
    """同一种来源读出两个数（只有一个号码）：不填、红框，不说成多张票。"""
    p = invoice.parse_text("发票号码：11111111111111111111\n贰佰圆整（小写）¥200.00\n叁佰圆整（小写）¥300.00")
    assert (p.amount, p.multi, p.check, p.mismatch) == (None, False, "mismatch", ["amount"])


def test_pretax_qr_detected_by_tax_alone():
    """读不到「合 计」那行的不含税金额、只有税额时：二维码 + 税额 = 价税合计 也认作不含税，不红框、不当来源。"""
    f = invoice.TextFacts(daxie=[Decimal("285.15")], totals=[Decimal("285.15")], tax=Decimal("16.14"))
    qr = invoice.parse_qr(f"01,32,,{NO2},269.01,20261120,,X")
    p = invoice.decide(f, [qr])
    assert (p.amount, p.check, p.mismatch) == ("285.15", "ok", [])
    # 只有小写一处 + 不含税二维码：不填（不能填成 269.01）
    f = invoice.TextFacts(totals=[Decimal("285.15")], tax=Decimal("16.14"))
    assert invoice.decide(f, [qr]).amount is None


def test_long_daxie_run_is_fast():
    """很长一串大写数字后面没有「圆」：正则有长度上限，不会卡住识别名额（PR-M 自审建议 5）。"""
    import time

    t = time.monotonic()
    assert invoice.daxie_amounts("壹" * 300_000) == []
    assert time.monotonic() - t < 2


# ---------------------------------------------------------------------------
# Codex 第 1 轮必须修 1–3


def test_text_and_qr_numbers_differ_fill_nothing():
    """文字号码是一张票、二维码是另一张票：不拼字段（金额、日期、号码都不填），按多张票提示。"""
    text = "发票号码 11111111111111111111 开票日期 2026年11月01日 壹佰元整 （小写）100.00"
    q = invoice.parse_qr("01,32,,22222222222222222222,100.00,20261201,,X")
    p = invoice.decide(invoice.text_facts(text), [q])
    assert p.multi and (p.amount, p.date, p.invoice_no, p.category) == (None, None, None, None)


def _page(no: str, total: str, day: str):
    from .invoice_fixtures import _lines

    lines = _lines(no, f"2026年11月{day}日", "*生产生活服务*住宿费", total, "0.00", total)
    return lines, f"01,32,,{no},{total},202611{day},,X"


def test_second_invoice_on_page_three_is_multi(tmp_path):
    """第 3 页才出现第二张票：也要看到，不填。"""
    p1, p3 = _page(NO2, "100.00", "20"), _page("24442000000087654321", "200.00", "21")
    p = _pdf(tmp_path, make_pdf(pages=[p1, ([], None), p3]))
    assert p.multi and (p.amount, p.date, p.invoice_no) == (None, None, None)
    # 第 3 页的票只有二维码（文字层没号码）也一样
    p = _pdf(tmp_path, make_pdf(pages=[p1, ([], None), ([], p3[1])]))
    assert p.multi and p.amount is None


def test_too_many_pages_or_unreadable_fills_nothing(tmp_path, monkeypatch):
    """超过 20 页：没法排除多张票，不填，reason=pages；抽图失败（不是因为图多图大）：reason=unreadable。"""
    one = _page(NO2, "100.00", "20")
    p = _pdf(tmp_path, make_pdf(pages=[one] + [([], None)] * 20))
    assert (p.reason, p.amount, p.invoice_no, p.multi) == ("pages", None, None, False)
    monkeypatch.setattr(invoice, "_gray", lambda _path: None)
    p = _pdf(tmp_path, make_pdf(pages=[one]))
    assert (p.reason, p.amount, p.invoice_no) == ("unreadable", None, None)


def _ofd_pages(numbers: list[str]) -> bytes:
    """多页 OFD：每页一张票（第 1 页是 make_ofd 的那张）。"""
    import io
    import zipfile

    from .invoice_fixtures import make_ofd

    src = zipfile.ZipFile(io.BytesIO(make_ofd(no=numbers[0])))
    page0 = src.read("Doc_0/Pages/Page_0/Content.xml").decode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in src.namelist():
            zf.writestr(name, src.read(name))
        for i, no in enumerate(numbers[1:], 1):
            zf.writestr(f"Doc_0/Pages/Page_{i}/Content.xml", page0.replace(numbers[0], no))
    return buf.getvalue()


def test_ofd_reads_all_pages(tmp_path):
    path = tmp_path / "a.ofd"
    path.write_bytes(_ofd_pages([NO2, NO2, "24442000000087654321"]))
    p = invoice.parse_file(path, "ofd", tmp_path)
    assert p.multi and p.amount is None
    path.write_bytes(_ofd_pages([NO2] * 21))
    p = invoice.parse_file(path, "ofd", tmp_path)
    assert (p.reason, p.amount) == ("pages", None)
    path.write_bytes(_ofd_pages([NO2, NO2]))  # 同一张票两页：照常
    assert invoice.parse_file(path, "ofd", tmp_path).amount == "128.00"


@pytest.mark.parametrize(
    "text",
    [
        "票价 合计\n" + "1" * 100_000,
        "票价 合计\n" + "1." * 50_000,
        "发票号码" + "1" * 100_000,
        "（小写）¥" + "1" * 100_000,
        "合计 CNY " + "1" * 100_000,
        "合 计 ¥" + "1" * 50_000 + " ¥" + "1" * 50_000,
        "票价 ¥" + "1" * 100_000,
        "1" * 100_000 + "%",
        "2026年" * 20_000,
        "开票日期" + "2026" * 25_000,
        "*" + "a" * 100_000,
        "*a" * 50_000,
        "壹" * 100_000,
        ("1" * 1000 + "\n") * 1000,
        # 标签后面一长串空白（PR-M Opus 老问题 1）；最后几条是 1 MB 量级
        "发票号码" + " " * 100_000,
        "发票号码" + "\n" * 100_000,
        "开票日期" + " " * 100_000,
        "（小写）" + " " * 100_000,
        "乘机日期" + " " * 100_000,
        "票价" + " " * 100_000,
        "合计" + " " * 100_000,
        ("发票号码" + " " * 1990 + "\n") * 500,
        "开票日期" + "\n" * 1_000_000,
        ("合 计 ¥1" + " " * 100 + "\n") * 9000,
        "壹圆" * 500_000,
    ],
)
def test_long_digit_runs_are_fast(text):
    """100 KB 量级的长数字串、重复片段：识别规则都在 1 秒内跑完（PR-M Codex 必须修 3）。"""
    import time

    t = time.monotonic()
    invoice.text_facts(text)
    assert time.monotonic() - t < 1, text[:20]


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("壹仟零伍拾圆零角伍分", "1050.05"),
        ("壹佰圆零角零分", "100.00"),
        ("壹佰圆零伍分", "100.05"),
        ("伍角整", "0.50"),
        ("零圆伍角", "0.50"),
        ("叁分", "0.03"),
    ],
)
def test_daxie_zero_jiao_fen_and_no_yuan(text, amount):
    """零角、零分、没有「圆」的角分写法都认（PR-M Opus 细节 1）。"""
    assert invoice.daxie_amounts(text) == [Decimal(amount)]


def test_remark_invoice_numbers_do_not_make_multi():
    """备注里的「原发票号码」「被红冲蓝字数电发票号码」不算这张票的号码，不判成多张票（PR-M Opus 建议 4）。"""
    text = (
        "发票号码：11111111111111111111\n开票日期：2026年11月20日\n壹佰圆整（小写）¥100.00\n"
        "备注：原发票号码：22222222222222222222 被红冲蓝字数电发票号码:33333333333333333333"
    )
    p = invoice.parse_text(text)
    assert (p.multi, p.invoice_no, p.amount) == (False, "11111111111111111111", "100.00")


# ---------------------------------------------------------------------------
# Codex 第 2 轮必须修 2：没读全（截断、超限、有图读不了）就什么都不填


def test_long_line_truncation_fills_nothing():
    """第 1 行是一张完整的票，另一行 2000 字之后藏着第二个发票号码：不能截掉后半行照填。"""
    first = "发票号码：11111111111111111111 开票日期：2026年11月20日 壹佰圆整（小写）¥100.00"
    text = first + "\n" + "x" * invoice.LINE_MAX + " 发票号码：22222222222222222222"
    p = invoice.parse_text(text)
    assert (p.reason, p.amount, p.date, p.invoice_no, p.category) == ("unreadable", None, None, None, None)
    assert invoice.parse_text(first).amount == "100.00"  # 去掉那行就照常


def test_ofd_text_over_limit_fills_nothing(tmp_path):
    """OFD 文字超过 TEXT_MAX：没读全，不填。"""
    import io
    import zipfile

    from .invoice_fixtures import make_ofd

    src = zipfile.ZipFile(io.BytesIO(make_ofd(no=NO2)))
    filler = "".join(
        f'<ofd:TextObject ID="{i + 100}"><ofd:TextCode>{"a" * 1000}</ofd:TextCode></ofd:TextObject>'
        for i in range(1100)
    )
    page = f'<ofd:Page xmlns:ofd="http://www.ofdspec.org/2016"><ofd:Content><ofd:Layer>{filler}</ofd:Layer></ofd:Content></ofd:Page>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in src.namelist():
            zf.writestr(name, src.read(name))
        zf.writestr("Doc_0/Pages/Page_1/Content.xml", page)
    path = tmp_path / "big.ofd"
    path.write_bytes(buf.getvalue())
    p = invoice.parse_file(path, "ofd", tmp_path)
    assert (p.reason, p.amount, p.date, p.invoice_no) == ("unreadable", None, None, None)


def test_unscannable_image_fills_nothing(tmp_path, monkeypatch):
    """有一张图解不出来（格式认不出、解码出错）：那页可能有另一张票的二维码，不填。"""
    monkeypatch.setattr(invoice, "_gray", lambda _path: None)
    p = invoice.parse_file(FIXTURES / "invoice_real_lodging.pdf", "pdf", tmp_path)
    assert (p.reason, p.amount, p.date, p.invoice_no) == ("unreadable", None, None, None)


@pytest.mark.parametrize(("limit", "value"), [("IMAGE_MAX", 10), ("IMAGE_COUNT_MAX", 0), ("IMAGE_PIXELS_MAX", 1)])
def test_qr_skipped_for_big_images_falls_back_to_text(tmp_path, monkeypatch, limit, value):
    """只因为图太大、太多没认二维码（高清底图的平台发票）：文字读全了、只有一个号码时照文字规则
    （PR-M Opus 第 2 轮建议 1）。
    文字规则仍要大写和小写两处一致才填；文字里没有号码（扫描件）或不止一个号码，不填。"""
    monkeypatch.setattr(invoice, limit, value)
    p = invoice.parse_file(FIXTURES / "invoice_real_lodging.pdf", "pdf", tmp_path)
    assert (p.amount, p.date, p.category, p.check, p.reason) == ("285.15", "2026-11-23", "amt_lodging", "none", None)
    assert p.invoice_no == "26322000009714071326"
    # 只有小写一处（没大写）：不填
    p = _pdf(tmp_path, make_pdf(no=NO2, daxie=None))
    assert (p.amount, p.reason, p.invoice_no) == (None, None, NO2)
    # 文字里没有号码（只有二维码的扫描件）：没法排除多张票
    p = _pdf(tmp_path, make_pdf(lines=[]))
    assert (p.reason, p.amount, p.invoice_no) == ("unreadable", None, None)
    # 文字里两个号码：多张票
    p = _pdf(tmp_path, make_pdf(pages=[_page(NO2, "100.00", "20"), _page("24442000000087654321", "200.00", "21")]))
    assert p.amount is None and (p.multi or p.reason)


# ---------------------------------------------------------------------------
# Opus 第 3 轮必须修：「电子票 + 扫描 / 拍照的票」合成的 PDF，不能因为大图没认二维码就按第一张填


OTHER = "01,32,,24442000000099999999,999.00,20261121,,X"


@pytest.mark.parametrize("factor", [12, 14])
def test_einvoice_plus_big_scanned_qr_page_fills_nothing(tmp_path, factor):
    """第 1 页电子票（文字 + 小二维码），第 2 页只有另一张票放大 factor 倍的二维码（模拟 300dpi 扫描或手机照片）：
    认出来就是多张票，认不出（图太大）也因为不止一页而不填。"""
    page1 = _page(NO2, "285.15", "20")
    p = _pdf(tmp_path, make_pdf(pages=[page1, ([], (OTHER, 4 * factor))]))
    assert (p.amount, p.date, p.invoice_no) == (None, None, None)
    assert p.multi or p.reason == "unreadable"


def test_big_image_skipped_keeps_decoded_qr_numbers(tmp_path, monkeypatch):
    """有图太大没看，但已经读到的二维码照样算数：
    - 两页、第 2 页的大图跳过：不止一页，不填；
    - 一页、文字是甲、小二维码是乙、另有一张大图跳过：甲乙两个号码 → 多张票，不填。"""
    monkeypatch.setattr(invoice, "IMAGE_MAX", 1_000_000)
    page1 = _page(NO2, "285.15", "20")
    big = (page1[1], 48)  # 甲自己的二维码放大，图文件超过 1 MB：跳过
    p = _pdf(tmp_path, make_pdf(pages=[page1, ([], big)]))
    assert (p.reason, p.amount, p.invoice_no) == ("unreadable", None, None)
    p = _pdf(tmp_path, make_pdf(pages=[(page1[0], [OTHER, big])]))
    assert p.multi and (p.amount, p.date, p.invoice_no) == (None, None, None)
    # 对照：一页、文字和小二维码都是甲、另有大图跳过：照文字规则填（单页高清底图的平台票）
    p = _pdf(tmp_path, make_pdf(pages=[(page1[0], [page1[1], big])]))
    assert (p.amount, p.invoice_no, p.reason, p.multi) == ("285.15", NO2, None, False)


# ---------------------------------------------------------------------------
# Codex 第 4 轮必须修：有图跳过时金额只照文字规则，读到的二维码金额不算来源，只能否决


def test_skipped_image_amount_follows_text_rule_only(tmp_path, monkeypatch):
    from .invoice_fixtures import _lines

    monkeypatch.setattr(invoice, "IMAGE_MAX", 1_000_000)
    qr = f"01,32,,{NO2},285.15,20261120,,X"
    big = (qr, 48)  # 放大的同一张二维码，图文件超过 1 MB：跳过

    def page(daxie="auto", code=qr):
        lines = _lines(NO2, "2026年11月20日", "*生产生活服务*住宿费", "269.01", "16.14", "285.15", daxie)
        return make_pdf(pages=[(lines, [code, big])])

    # (1) 文字只有小写一处 + 读到金额相同的二维码 + 有图跳过：二维码不算来源，不填
    p = _pdf(tmp_path, page(daxie=None))
    assert (p.amount, p.reason, p.multi, p.invoice_no) == (None, None, False, NO2)
    assert (p.check, p.mismatch) == ("ok", [])  # 二维码和文字对得上，只是来源不够两处
    # (2) 大写和小写一致 + 读到金额相同的二维码 + 有图跳过：照文字填
    p = _pdf(tmp_path, page())
    assert (p.amount, p.date, p.invoice_no, p.check, p.mismatch) == ("285.15", "2026-11-20", NO2, "ok", [])
    # (3) 大写和小写一致 + 读到同号、金额不同的二维码 + 有图跳过：不填，红框
    p = _pdf(tmp_path, page(code=f"01,32,,{NO2},300.00,20261120,,X"))
    assert (p.amount, p.check, p.mismatch, p.multi) == (None, "mismatch", ["amount"], False)


def test_skipped_image_qr_checked_against_every_text_amount_and_date(tmp_path, monkeypatch):
    """有图跳过时，读到的二维码和文字里每个金额、开票日期都要比（PR-M Codex 第 5 轮必须修）。"""
    from .invoice_fixtures import _lines

    monkeypatch.setattr(invoice, "IMAGE_MAX", 1_000_000)
    big = (f"01,32,,{NO2},285.15,20261120,,X", 48)  # 图文件超过 1 MB：跳过

    def page(code, daxie="auto"):
        lines = _lines(NO2, "2026年11月20日", "*生产生活服务*住宿费", "269.01", "16.14", "285.15", daxie)
        return make_pdf(pages=[(lines, [code, big])])

    # 文字只有小写 285.15，二维码 300.00：不填，红框
    p = _pdf(tmp_path, page(f"01,32,,{NO2},300.00,20261120,,X", daxie=None))
    assert (p.amount, p.check) == (None, "mismatch") and "amount" in p.mismatch
    # 金额都对上、二维码日期和开票日期不同：金额照填，日期留文字的，标「日期对不上」
    p = _pdf(tmp_path, page(f"01,32,,{NO2},285.15,20261121,,X"))
    assert (p.amount, p.date, p.check, p.mismatch) == ("285.15", "2026-11-20", "mismatch", ["date"])
    # 号码、金额、日期都对上：ok
    p = _pdf(tmp_path, page(f"01,32,,{NO2},285.15,20261120,,X"))
    assert (p.amount, p.check, p.mismatch) == ("285.15", "ok", [])


def test_skipped_image_pretax_qr_does_not_veto(tmp_path, monkeypatch):
    """有图跳过时，二维码是不含税金额（269.01，税额 16.14）：照 decide() 豁免，不否决，
    照大写和小写填 285.15（PR-M Opus 第 5 轮建议 1）。"""
    from .invoice_fixtures import _lines

    monkeypatch.setattr(invoice, "IMAGE_MAX", 1_000_000)
    big = (f"01,32,,{NO2},285.15,20261120,,X", 48)
    lines = _lines(NO2, "2026年11月20日", "*生产生活服务*住宿费", "269.01", "16.14", "285.15")
    p = _pdf(tmp_path, make_pdf(pages=[(lines, [f"01,32,,{NO2},269.01,20261120,,X", big])]))
    assert (p.amount, p.check, p.mismatch) == ("285.15", "ok", [])
