"""电子发票（PDF、OFD）识别：读文字层填表，PDF 再用二维码核对（PR-G；PR-M 改成不分票种的通用规则）。

不用 AI、不调云接口，全在本机：
- PDF：`pdfinfo` 读页数，`pdftotext -layout`（poppler）读最多 20 页文字；`pdfimages` 抽这些页的图，zxing-cpp 认二维码。
  子进程都有超时（10 秒），同时最多 2 个识别在跑（容器 256 MB，子进程也算在里面）。
- OFD：ZIP 包，读 `Doc_*/Pages/Page_*/Content.xml` 里的 TextCode；解压总量有上限（防 ZIP 炸弹），
  带 DOCTYPE / ENTITY 的 XML 直接不读（不展开实体）。
- 认不出就返回空结果，不报错：用户照常手填。

通用规则（PR-M，黄总 12/1 10:54；不按票种写模板）：
1. 金额要两个来源对得上才填：①大写金额；②文字里的价税合计（小写）、行程单的「合计 CNY」、铁路客票的票价；
   ③二维码金额。只有一个来源 → 不填。来源之间有对不上的 → mismatch 红框（有两个一致的照填那个，没有就不填）。
2. 二维码先校验格式（首段 01、票种两位数字、号码 / 金额 / 日期合法），不合格当没读到。
3. 二维码金额 = 不含税合计、或 + 税额 = 价税合计 → 二维码是不含税金额：不算来源，也不算对不上。
   数电票（含航空行程单）二维码是价税合计，旧版电子普票 / 纸票的二维码可能是不含税。
4. 「合计」只认行程单那种「合计 CNY」，不认普通发票「合 计 ¥不含税 ¥税额」那行，也不取最大的数。
5. 一个文件里有多张票（文字、二维码里不止一个发票号码，含文字和二维码号码不同）→ 什么都不填，multi=True；
   超过 20 页或没读全 → 没法排除多张票，也什么都不填，reason 说明原因。同一种金额来源读出不同的数 → 不填，红框。
6. 类别：先看项目名称星号里的简称，再看后面的名称，再看行程单 / 铁路客票抬头；不全文搜（销售方名称会带偏）。
7. 日期：行程单 / 铁路客票取第一段的乘机 / 乘车日期，否则开票日期（文字优先，二维码兜底）。
8. 手续费票（PR-R）：文字里（去掉空白，任何位置）既有「铁路电子客票」，又有「退票费」「改签费」「手续费」之一，
   金额一律不填，reason=rail_fee，让人按票上的手续费自己填——票面上的原票价可能和大写、甚至二维码对得上，
   填进去就多报了。对所有发票都生效，不看标题在哪、是不是认成了铁路客票：宁可留空，不多报。「始发改签」不算。
   铁路客票这个票种（交通类别、取乘车日期）另按票面开头的标题认（规则 6、7）。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree

from .storage.sniff import is_ofd, zip_dir_ok

TIMEOUT = 10
TEXT_MAX = 1024 * 1024  # 文字层最多读 1 MB
IMAGE_MAX = 4 * 1024 * 1024  # 抽出来的单张图超过 4 MB 不认（发票二维码只有几十 KB）
IMAGE_PIXELS_MAX = 4_000_000  # pdfimages -list 里有比这大的图就不抽（PR #11 Opus 建议 1）
IMAGE_COUNT_MAX = 120  # 20 页 × 每页二维码、印章、徽标及其蒙版
PAGE_MAX = 20  # 多张票要看全每一页：最多读 20 页，再多就不自动填（PR-M Codex 必须修 2）
# 每行最多看这么多字（正则不会在超长行上耗时）；有更长的行 = 没读全，什么都不填（PR-M Codex 第 2 轮必须修 2）
LINE_MAX = 2000
CHILD_AS = 256 * 1024 * 1024  # 子进程地址空间上限
CHILD_FSIZE = 16 * 1024 * 1024  # 子进程单个输出文件上限
OFD_TOTAL_MAX = 20 * 1024 * 1024  # OFD 解压后总量上限
OFD_PAGE_MAX = 2 * 1024 * 1024  # 单页 Content.xml 上限
_slots = threading.BoundedSemaphore(2)

# 类别：按关键字，先匹配先得；都不像就留空（前端先记在办公费）
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("amt_lodging", ("住宿", "酒店")),
    ("amt_entertain", ("餐饮",)),
    ("amt_transport", ("运输", "客运", "机票", "火车", "铁路", "车票", "航空", "通行", "停车", "加油", "汽油", "柴油")),
    ("amt_office", ("办公", "文具", "纸制品", "耗材", "印刷")),
]


@dataclass
class Parsed:
    invoice_no: str | None = None
    date: str | None = None  # YYYY-MM-DD
    amount: str | None = None  # 价税合计（小写），两位小数；两个来源对不上或只有一个来源时为空
    item: str | None = None  # 项目名称星号后面那段，如「住宿费」
    category: str | None = None  # amt_transport / amt_lodging / amt_entertain / amt_office
    check: str = "none"  # ok：二维码和文字对上；mismatch：有对不上的（含文字自己对不上）；none：没二维码
    mismatch: list[str] = field(default_factory=list)  # invoice_no / amount / date
    multi: bool = False  # 一个文件里有多张票（或号码对不上）：什么都不填，前端提示拆开再传
    reason: str | None = None  # 没读完整个文件、没法确认是不是只有一张票时什么都不填：pages 页数太多；unreadable 读不全
    # rail_fee：铁路客票的退票、改签手续费票，金额不填（PR-R）

    def json(self) -> dict:
        return asdict(self)


def category_of(item: str | None) -> str | None:
    if not item:
        return None
    for f, words in CATEGORY_RULES:
        if any(w in item for w in words):
            return f
    return None


def _money(raw: str) -> Decimal | None:
    try:
        v = Decimal(raw.replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return v if v.is_finite() else None


def _date(y: str, m: str, d: str) -> str | None:
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


_DIGITS = {"零": 0, "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5, "陆": 6, "柒": 7, "捌": 8, "玖": 9}
_UNITS = {"拾": 10, "佰": 100, "仟": 1000}
# 圆前面的整数部分可以没有（「伍角整」）；零角、零分照认（「壹佰圆零角伍分」「壹佰圆零伍分」）
_DAXIE = re.compile(
    r"(?=[零壹贰叁肆伍陆柒捌玖拾佰仟万亿])(?:([零壹贰叁肆伍陆柒捌玖拾佰仟万亿]{1,20})[圆元])?(?:([零壹贰叁肆伍陆柒捌玖])角)?零?(?:([零壹贰叁肆伍陆柒捌玖])分)?([整正])?"
)


def _daxie_int(s: str) -> int | None:
    total = section = num = 0
    for ch in s:
        if ch in _DIGITS:
            num = _DIGITS[ch]
        elif ch in _UNITS:
            if num == 0 and ch != "拾":
                return None
            section += (num or 1) * _UNITS[ch]
            num = 0
        elif ch == "万":
            total += (section + num) * 10_000
            section = num = 0
        else:  # 亿
            total = (total + section + num) * 100_000_000
            section = num = 0
    return total + section + num


def daxie_amounts(text: str) -> list[Decimal]:
    """大写金额（壹贰叁… 圆 角 分 整）→ 数字，去重保序。要以 整/正/角/分 收尾，免得把「万元」这类字眼当金额。"""
    out: list[Decimal] = []
    for m in _DAXIE.finditer(re.sub(r"\s+", "", text)):
        whole, jiao, fen, zheng = m.groups()
        whole = whole or ""
        if not (zheng or jiao or fen) or not any(c in "壹贰叁肆伍陆柒捌玖" for c in whole + (jiao or "") + (fen or "")):
            continue
        if not whole and zheng and not (jiao or fen):
            continue
        n = _daxie_int(whole)
        if n is None:
            continue
        v = Decimal(n) + Decimal(_DIGITS[jiao] if jiao else 0) / 10 + Decimal(_DIGITS[fen] if fen else 0) / 100
        v = v.quantize(Decimal("0.01"))
        if v > 0 and v not in out:
            out.append(v)
    return out


_AMT = r"(?<![\d,.])(\d[\d,]{0,15}\.\d{2})(?!\d)"
# 只认票头那种「发票号码」：前面紧挨着汉字的（备注里「原发票号码」「红冲蓝字数电发票号码」）不算（PR-M Opus 建议 4）
_NO = re.compile(r"(?<![\u4e00-\u9fff])发票号码\s*(?:[:：]\s*)?(\d{8,20})(?!\d)")
_YMD = r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
_ISSUE = re.compile(r"(?:开票|填开)日期\s*(?:[:：]\s*)?(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})")
_TRAVEL_LABEL = re.compile(r"(?:乘机|乘车)日期\s*(?:[:：]\s*)?" + _YMD)
_TOTAL = re.compile(r"[（(]\s*小\s*写\s*[)）]\s*(?:[¥￥]\s*)?" + _AMT)
# 同一行里的「合计 CNY 780.00」；不跨行（表头「合计」下一行第一个数是票价，PR-M 自审建议 1）
_CNY_TOTAL = re.compile(r"(?<![税价])合[ \t]*计[ \t]*(?:[:：][ \t]*)?CNY[ \t]*" + _AMT)
# 票面标题「电子发票（…）」：只看去空白后文字里的第一个、而且在开头 TITLE_HEAD 个字以内的（真票、合成票的标题都在
# 最前面，行程单前面有几个字的票头）。项目名称里写着「电子发票（铁路电子客票）退票费」的普通发票，第一个标题是
# 「电子发票（普通发票）」，不算铁路客票（PR #22 Codex 第 3 轮）
_TITLE = re.compile(r"电子发票[（(]([^（()）]{1,20})[)）]")
TITLE_HEAD = 60
_RAIL_FARE = re.compile(r"票\s*价\s*(?:[:：]\s*)?[¥￥]\s*" + _AMT)
_ITEM = re.compile(r"\*([^*\s]+)\*([^\s*]*)")
# 普通发票「合 计 ¥不含税 ¥税额」那行：只用来认二维码是不是不含税金额，不当价税合计
_SUBTOTAL = re.compile(r"(?<![税价])合\s*计\s*[¥￥]\s*" + _AMT + r"\s+[¥￥]\s*" + _AMT)


@dataclass
class TextFacts:
    """文字层里读到的东西（都去重保序），交给 decide() 按通用规则定结果。"""

    numbers: list[str] = field(default_factory=list)
    issue_dates: list[str] = field(default_factory=list)
    travel_date: str | None = None
    daxie: list[Decimal] = field(default_factory=list)
    totals: list[Decimal] = field(default_factory=list)
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    abbr: str | None = None  # 项目名称星号里的简称，如「运输服务」
    item: str | None = None
    kind: str = "general"  # itinerary（行程单）/ rail（铁路客票）/ general
    fee: bool = False  # 有「铁路电子客票」又有「退票费」「改签费」「手续费」：手续费票，金额不填（规则 8，PR-R）
    truncated: bool = False  # 有超过 LINE_MAX 的行或文字超过 TEXT_MAX：没读全


def _add(xs: list, v) -> None:
    if v is not None and v not in xs:
        xs.append(v)


def _column_total(lines: list[str]) -> list[Decimal]:
    """行程单表格：表头一行「票价 燃油附加费 … 合计」，下一两行是「CNY 587.16 … CNY 780.00」。合计取同一列的值；
    表头列数和值的个数对不上时，「合计」在最后一列就取最后一个 CNY 值。取到的数要不小于同一行别的 CNY 数。"""
    out: list[Decimal] = []
    for i, ln in enumerate(lines):
        compact = re.sub(r"\s+", "", ln)
        if "合计" not in compact or "价税合计" in compact or re.search(r"\d", ln):
            continue
        heads = ln.split()
        idx = heads.index("合计") if "合计" in heads else (len(heads) - 1 if compact.endswith("合计") else None)
        if idx is None:
            continue
        for nxt in [x for x in lines[i + 1 : i + 4] if x.strip()][:2]:
            # 数字都从一串数字的开头匹配、长度有上限：长数字行上不会每个位置都重扫一遍
            toks = re.findall(r"CNY\s{0,3}\d[\d,]{0,15}\.\d{2}|(?<![\d.])\d{1,3}(?:\.\d{1,4})?%|免税|不征税", nxt)
            cny = [_money(t[3:].strip()) for t in toks if t.startswith("CNY")]
            if len(cny) < 2:
                continue
            if len(toks) == len(heads):
                pick = toks[idx]
            elif idx == len(heads) - 1:
                pick = toks[-1]
            else:
                break
            v = _money(pick[3:].strip()) if pick.startswith("CNY") else None
            if v is not None and all(c is not None and c <= v for c in cny):
                _add(out, v)
            break
    return out


def text_facts(text: str) -> TextFacts:
    f = TextFacts()
    lines = text[: TEXT_MAX + 1].splitlines()
    f.truncated = len(text) > TEXT_MAX or any(len(ln) > LINE_MAX for ln in lines)
    if f.truncated:
        return f  # 不再往下读：decide() 什么都不填
    text = "\n".join(lines)
    compact = re.sub(r"\s+", "", text)
    if "行程单" in compact:
        f.kind = "itinerary"
    elif (t := _TITLE.search(compact)) and t.start() < TITLE_HEAD and t.group(1) == "铁路电子客票":
        # 只认票面开头的标题：普通发票的项目名里写着「铁路电子客票退票费」不算铁路客票（PR #22 Codex 第 2、3 轮）
        f.kind = "rail"
    # 手续费票：和票种分开认，不看标题位置（PR #22 Codex 第 4 轮）
    f.fee = "铁路电子客票" in compact and bool(re.search(r"退票费|改签费|手续费", compact))
    for m in _NO.finditer(text):
        _add(f.numbers, m.group(1))
    issue_spans = []
    for m in _ISSUE.finditer(text):
        _add(f.issue_dates, _date(*m.groups()))
        issue_spans.append(m.span())
    if f.kind != "general":
        if m := _TRAVEL_LABEL.search(text):
            f.travel_date = _date(*m.groups())
        else:
            for m in re.finditer(_YMD, text):
                if not any(a <= m.start() < b for a, b in issue_spans) and (d := _date(*m.groups())):
                    f.travel_date = d
                    break
    f.daxie = daxie_amounts(text)
    for m in _TOTAL.finditer(text):
        _add(f.totals, _money(m.group(1)))
    for m in _CNY_TOTAL.finditer(text):
        _add(f.totals, _money(m.group(1)))
    for v in _column_total(text.splitlines()):
        _add(f.totals, v)
    if f.kind == "rail":
        for m in _RAIL_FARE.finditer(text):
            _add(f.totals, _money(m.group(1)))
    if m := _SUBTOTAL.search(text):
        f.subtotal, f.tax = _money(m.group(1)), _money(m.group(2))
    if m := _ITEM.search(text):
        f.abbr, f.item = m.group(1), m.group(2) or None
    return f


def category_for(f: TextFacts) -> str | None:
    """星号里的简称 → 后面的项目名 → 行程单 / 铁路客票抬头。"""
    for s in (f.abbr, f.item):
        if c := category_of(s):
            return c
    return "amt_transport" if f.kind != "general" else None


def parse_qr(raw: str) -> dict | None:
    """发票二维码 → {invoice_no, amount, date}；格式不对（任何一项不合法）返回 None，当没读到。
    数电票 `01,票种,,20 位发票号码,金额,YYYYMMDD,,校验码`；
    旧版电子普票 `01,票种,发票代码,8 位号码,金额,YYYYMMDD,校验码,…`。"""
    parts = raw.strip().split(",")
    if len(parts) < 7 or parts[0] != "01" or not re.fullmatch(r"\d{2}", parts[1]):
        return None
    code, no, amt, d = parts[2], parts[3], parts[4], parts[5]
    if code == "":
        if not re.fullmatch(r"\d{20}", no):
            return None
    elif not (re.fullmatch(r"\d{10}|\d{12}", code) and re.fullmatch(r"\d{8}", no)):
        return None
    if not re.fullmatch(r"\d{1,9}\.\d{2}", amt) or Decimal(amt) <= 0:
        return None
    date = _date(d[:4], d[4:6], d[6:8]) if re.fullmatch(r"\d{8}", d) else None
    if date is None:
        return None
    return {"invoice_no": no, "amount": Decimal(amt), "date": date}


def decide(f: TextFacts, qrs: list[dict]) -> Parsed:
    """按通用规则把文字和二维码合成结果（见文件开头）。"""
    # 文字没读全（有截断）：没法排除后面还有一张票，什么都不填
    if f.truncated:
        return Parsed(reason="unreadable")
    # 文字和二维码里出现不止一个发票号码（包括文字号码和二维码号码不同）：可能是两张票拼的，什么都不填、不拼字段
    if len({q["invoice_no"] for q in qrs} | set(f.numbers)) > 1:
        return Parsed(multi=True)
    q = qrs[0] if qrs else None
    p = Parsed(check="ok" if q else "none", item=f.item)
    p.category = category_for(f)

    text_no = f.numbers[0] if f.numbers else None
    p.invoice_no = q["invoice_no"] if q else text_no

    issue = f.issue_dates[0] if f.issue_dates else None
    if q and issue and issue != q["date"]:
        p.mismatch.append("date")
    p.date = f.travel_date or issue or (q["date"] if q else None)

    # 同一种来源读出不同的数（版式怪、或多张票只读到一个号码）：不填，红框
    ambiguous = len(f.daxie) > 1 or len(f.totals) > 1
    d = f.daxie[0] if len(f.daxie) == 1 else None
    t = f.totals[0] if len(f.totals) == 1 else None
    qa = q["amount"] if q else None
    ref = t if t is not None else d
    if qa is not None and _pretax_qr(qa, f, ref):
        qa = None  # 二维码是不含税金额：不算来源，也不算对不上
    sources = [x for x in (d, t, qa) if x is not None]
    agreed = next((v for v in sources if sources.count(v) >= 2), None)
    if f.fee:
        p.reason = "rail_fee"
    elif agreed is not None and not ambiguous:
        p.amount = str(agreed)
    if len(set(sources)) > 1 or ambiguous:
        p.mismatch.append("amount")
    if p.mismatch:
        p.check = "mismatch"
    return p


def _pretax_qr(qa: Decimal, f: TextFacts, ref: Decimal | None) -> bool:
    """二维码金额是不含税金额（= 合计行不含税，或 + 税额 = 价税合计）：不算来源，也不算对不上。
    decide() 和有图跳过时共用。"""
    return ref is not None and qa != ref and (qa == f.subtotal or bool(f.tax and qa + f.tax == ref))


def parse_text(text: str) -> Parsed:
    """只有文字（OFD、没读到二维码的 PDF）：同一套规则，金额要大写和合计两处一致。"""
    return decide(text_facts(text), [])


# ---------------------------------------------------------------------------
# PDF


def _limits(fsize: int):
    def apply() -> None:  # 子进程里、exec 之前：地址空间、写文件大小都封顶（macOS 不支持的就算了）
        for what, v in ((resource.RLIMIT_AS, CHILD_AS), (resource.RLIMIT_FSIZE, fsize)):
            try:
                resource.setrlimit(what, (v, v))
            except (ValueError, OSError):
                pass

    return apply


def _run(args: list[str], stdout: Path | None = None, fsize: int = CHILD_FSIZE) -> bool:
    """跑 poppler 的命令：超时 10 秒、限内存和输出文件大小；输出写文件（不在本进程里攒），返回是否正常结束。"""
    try:
        with open(stdout or os.devnull, "wb") as out:
            r = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=TIMEOUT,
                check=False,
                preexec_fn=_limits(fsize),  # 子进程里只调 setrlimit，不碰别的锁
            )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _read(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            return f.read(TEXT_MAX).decode("utf-8", "replace")
    except OSError:
        return ""


def pdf_pages(path: Path, workdir: Path) -> int | None:
    """`pdfinfo` 读页数；读不出返回 None。"""
    with tempfile.TemporaryDirectory(dir=workdir) as d:
        out = Path(d) / "info.txt"
        if not _run(["pdfinfo", str(path)], stdout=out, fsize=64 * 1024):
            return None
        m = re.search(r"^Pages:\s{1,20}(\d{1,6})\s*$", _read(out), re.MULTILINE)
        return int(m.group(1)) if m else None


def pdf_text(path: Path, workdir: Path) -> tuple[str, bool]:
    """前 PAGE_MAX 页的文字和「读全了没有」（超时、出错、超过 1 MB 被截断都算没读全）。"""
    with tempfile.TemporaryDirectory(dir=workdir) as d:
        out = Path(d) / "t.txt"
        ok = _run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-l", str(PAGE_MAX), str(path), "-"], stdout=out, fsize=TEXT_MAX
        )
        return _read(out), ok and out.stat().st_size < TEXT_MAX


def _images_small(path: Path, d: str) -> str:
    """`pdfimages -list` 看前 PAGE_MAX 页：ok 图不多、没有特别大的（发票只有二维码、印章几张小图）；
    big 图太多或太大（不抽）；fail 列不出来。"""
    lst = Path(d) / "list.txt"
    if not _run(["pdfimages", "-list", "-f", "1", "-l", str(PAGE_MAX), str(path)], stdout=lst, fsize=256 * 1024):
        return "fail"
    rows = [x.split() for x in _read(lst).splitlines()[2:] if x.strip()]
    if len(rows) > IMAGE_COUNT_MAX:
        return "big"
    try:
        return "ok" if all(int(r[3]) * int(r[4]) <= IMAGE_PIXELS_MAX for r in rows) else "big"
    except (IndexError, ValueError):
        return "fail"


def _gray(path: Path) -> tuple[bytes, int, int] | str | None:
    """pdfimages 输出的 PNM（P4/P5/P6）转成 8 位灰度。"""
    data = path.read_bytes()
    m = re.match(rb"(P[456])\s+(?:#[^\n]*\s+)*(\d+)\s+(\d+)\s+(?:(\d+)\s)?", data)
    if not m:
        return None
    kind, w, h = m.group(1), int(m.group(2)), int(m.group(3))
    if kind == b"P4":  # PBM 的 maxval 不存在，正则多吃的一组要还回去
        start = m.start(4) if m.group(4) else m.end()
    else:
        start = m.end()
    px = data[start:]
    if kind == b"P5":
        return (px[: w * h], w, h) if len(px) >= w * h else None
    if kind == b"P6":
        return (px[1 : 3 * w * h : 3], w, h) if len(px) >= 3 * w * h else None  # 取绿色通道
    row = (w + 7) // 8
    if w * h > 1_000_000:  # 逐像素转换慢，二维码用不着这么大
        return QR_SKIPPED
    if len(px) < row * h:
        return None
    out = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            if not (px[y * row + x // 8] >> (7 - x % 8)) & 1:  # PBM 1 = 黑
                out[y * w + x] = 255
    return bytes(out), w, h


QR_SKIPPED = "skipped"


def pdf_qrs(path: Path, workdir: Path) -> tuple[list[dict], str]:
    """前 PAGE_MAX 页图里格式合格的发票二维码（parse_qr 的结果，按发票号码去重）和状态：
    ok 每张图都看过；skipped 有图因为太多、太大没看（已经读到的二维码照样带回，调用方和文字号码合起来数，
    PR-M Opus 第 3 轮必须修）；fail 抽图失败、格式认不出、解码出错（没读全，PR-M Codex 第 2 轮必须修 2）。"""
    import zxingcpp

    found: list[dict] = []
    status = "ok"
    with tempfile.TemporaryDirectory(dir=workdir) as d:
        listed = _images_small(path, d)
        if listed != "ok":
            return found, ("skipped" if listed == "big" else "fail")
        if not _run(["pdfimages", "-f", "1", "-l", str(PAGE_MAX), str(path), f"{d}/i"]):
            return found, "fail"
        for f in sorted(Path(d).glob("i-*")):
            if f.stat().st_size > IMAGE_MAX:
                status = "skipped"
                continue
            g = _gray(f)
            if g is None:
                return found, "fail"
            if isinstance(g, str):
                status = "skipped"
                continue
            if g[1] < 21 or g[2] < 21:  # 太小，放不下二维码
                continue
            try:
                codes = zxingcpp.read_barcodes(memoryview(g[0]).cast("B", (g[2], g[1])))
            except Exception:  # noqa: BLE001
                return found, "fail"
            for c in codes:
                q = parse_qr(c.text)
                if q and all(x["invoice_no"] != q["invoice_no"] for x in found):
                    found.append(q)
    return found, status


# ---------------------------------------------------------------------------
# OFD


_PAGE = re.compile(r"^Doc_\d+/Pages/Page_\d+/Content\.xml$", re.IGNORECASE)


def _page_no(name: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d{1,6}", name))


def ofd_read(path: Path) -> tuple[str, str | None]:
    """所有页的 TextCode 文字和没读全的原因（pages：超过 PAGE_MAX 页；unreadable：坏包、超限、带 DOCTYPE 的页）。"""
    if not zip_dir_ok(path):
        return "", "unreadable"
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if sum(i.file_size for i in infos) > OFD_TOTAL_MAX:
                return "", "unreadable"
            pages = sorted((i for i in infos if _PAGE.match(i.filename)), key=lambda i: _page_no(i.filename))
            if len(pages) > PAGE_MAX:
                return "", "pages"
            lines: list[str] = []
            for i in pages:
                if i.file_size > OFD_PAGE_MAX:
                    return "", "unreadable"
                with zf.open(i) as f:
                    raw = f.read(OFD_PAGE_MAX + 1)
                if len(raw) > OFD_PAGE_MAX or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                    return "", "unreadable"
                root = ElementTree.fromstring(raw)
                lines += [el.text or "" for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "TextCode"]
            text = "\n".join(lines)
            # 文字超过上限：没读全（PR-M Codex 第 2 轮必须修 2）
            return (text, None) if len(text) <= TEXT_MAX else ("", "unreadable")
    except (zipfile.BadZipFile, OSError, ElementTree.ParseError, ValueError, RuntimeError):
        return "", "unreadable"


def ofd_text(path: Path) -> str:
    return ofd_read(path)[0]


# ---------------------------------------------------------------------------
# 入口


def parse_file(path: Path, ext: str, workdir: Path, *, with_qr: bool = True, wait: bool = True) -> Parsed:
    """ext：pdf / ofd。任何意外都返回空结果（照常手填），不抛出。wait=False（上传时顺手读号码）：
    两个识别都在跑就不等，直接返回空结果，不拖慢上传。"""
    if not _slots.acquire(blocking=wait):
        return Parsed()
    try:
        # 多张票要看全每一页才能排除：页数太多、读不全就什么都不填，告诉前端原因（PR-M Codex 必须修 2）
        if ext == "ofd":
            text, reason = ofd_read(path)
            return Parsed(reason=reason) if reason else parse_text(text)
        pages = pdf_pages(path, workdir)
        if pages is None:
            return Parsed(reason="unreadable")
        if pages > PAGE_MAX:
            return Parsed(reason="pages")
        text, ok = pdf_text(path, workdir)
        if not ok:
            return Parsed(reason="unreadable")
        facts = text_facts(text)
        qrs, status = pdf_qrs(path, workdir) if with_qr else ([], "ok")
        if status == "fail":
            return Parsed(reason="unreadable")
        if status == "skipped":
            # 有图太多、太大没认二维码：已经读到的二维码号码和文字号码合起来不止一个 → 多张票，不填。
            # 只有一页（平台票的高清底图）、文字读全了、文字里正好一个号码时，才照文字规则（仍要两处金额一致才填）；
            # 多页的可能是「电子票 + 扫描 / 拍照的票」，没法排除多张票，不填（PR-M Opus 第 3 轮必须修）
            if len({q["invoice_no"] for q in qrs} | set(facts.numbers)) > 1:
                return Parsed(multi=True)
            if pages != 1 or facts.truncated or len(facts.numbers) != 1:
                return Parsed(reason="unreadable")
            # 金额只照文字规则（大写和小写 / 合计两处一致），读到的二维码金额不算来源（有图没看，可能少了别的来源）；
            # 读到的二维码金额和文字金额对不上：不填，红框（PR-M Codex 第 4 轮必须修）。日期、号码来自文字
            # 读到的二维码和文字里每个金额（大写、小写 / 合计）、开票日期逐一比：金额对不上不填，
            # 日期对不上照 decide() 留文字日期；都标红框。不含税的二维码金额照 decide() 豁免。
            # 号码、金额、日期都能比且都对上才 check=ok（PR-M Codex 第 5 轮必须修、Opus 第 5 轮建议 1）
            p = decide(facts, [])
            if qrs:
                amounts = set(facts.daxie) | set(facts.totals)
                ref = facts.totals[0] if len(facts.totals) == 1 else facts.daxie[0] if len(facts.daxie) == 1 else None
                issue = facts.issue_dates[0] if facts.issue_dates else None
                for q in qrs:
                    pretax = _pretax_qr(q["amount"], facts, ref)
                    if not pretax and any(v != q["amount"] for v in amounts) and "amount" not in p.mismatch:
                        p.mismatch.append("amount")
                    if issue and q["date"] != issue and "date" not in p.mismatch:
                        p.mismatch.append("date")
                if "amount" in p.mismatch:
                    p.amount = None
                p.check = "mismatch" if p.mismatch else "ok" if amounts and issue else "none"
            return p
        return decide(facts, qrs)
    except Exception:  # noqa: BLE001
        return Parsed()
    finally:
        _slots.release()


def is_ofd_limited(path: Path) -> bool:
    """上传 / 识别时认 OFD：和识别共用同时 2 个的名额（PR #11 Opus 建议 3）。"""
    with _slots:
        return is_ofd(path)


if __name__ == "__main__":  # 镜像自检：python -m app.invoice 发票.pdf
    target = Path(sys.argv[1])
    print(json.dumps(parse_file(target, target.suffix.lstrip(".").lower(), Path(tempfile.gettempdir())).json()))
