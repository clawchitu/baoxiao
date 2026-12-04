"""黄金样本场景（plan.md 3.3）。人名、手机号、金额全部虚构。

场景用新代码的数据类描述，`original.py` 把它转换成原版的接口调用。记账按日期顺序录入，消掉 D1 的行序差异。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from app.rules import Attachment, Entry, Header, Trip

CATEGORY_FIELDS = (
    ("amt_transport", "交通费"),
    ("amt_lodging", "住宿费"),
    ("amt_entertain", "招待费"),
    ("amt_office", "办公费"),
)
TODAY = dt.date(2026, 12, 3)
_BASE = dt.datetime(2026, 9, 1, 8, 0, 0)


def d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


@dataclass
class Scenario:
    name: str
    months: list[str]
    header: Header = field(default_factory=lambda: Header("王小明", "市场部"))
    trips: list[Trip] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)

    def _stamp(self) -> dt.datetime:
        n = len(self.trips) + len(self.entries)
        return _BASE + dt.timedelta(minutes=n)

    def trip(self, region: str, start: str, end: str | None = None) -> str:
        tid = f"t{len(self.trips) + 1}"
        self.trips.append(Trip(tid, region, d(start), d(end or start), self._stamp()))
        return tid

    def entry(self, date: str, *, trip: str | None = None, client: str | None = None, t="0", lo="0", e="0", o="0",
              desc: str = "") -> str:  # fmt: skip
        when = d(date)
        # 原来要求按日期顺序录入（新版按日期排、原版按录入先后，D1）；黄总 12/4 起两边都按录入先后，不再需要
        eid = f"e{len(self.entries) + 1}"
        self.entries.append(
            Entry(
                eid,
                "trip" if trip else "local",
                when,
                self._stamp(),
                trip_id=trip,
                client=client,
                amt_transport=Decimal(t),
                amt_lodging=Decimal(lo),
                amt_entertain=Decimal(e),
                amt_office=Decimal(o),
                description=desc,
            )
        )
        return eid

    def att(self, entry_id: str, kind: str = "invoice") -> str:
        aid = f"a{len(self.attachments) + 1}"
        self.attachments.append(Attachment(aid, kind, entry_id=entry_id))  # type: ignore[arg-type]
        return aid


def multi_day_trip() -> Scenario:
    s = Scenario("单个行程多天多类别", ["2026-11"], header=Header("王小明", "市场部", "11 月苏州项目"))
    t = s.trip("苏州", "2026-11-03", "2026-11-06")
    e1 = s.entry("2026-11-03", trip=t, t="153.5", desc="高铁")
    e2 = s.entry("2026-11-03", trip=t, lo="450", desc="住宿")
    e3 = s.entry("2026-11-04", trip=t, lo="450", e="680", desc="住宿")
    s.entry("2026-11-05", trip=t, o="35.8", t="22", desc="打印、打车")
    e5 = s.entry("2026-11-06", trip=t, t="153.5", desc="高铁")
    for eid in (e1, e2, e3, e3, e5):
        s.att(eid)
    return s


def same_day_trip() -> Scenario:
    s = Scenario("当天往返", ["2026-11"])
    t = s.trip("无锡", "2026-11-10")
    s.att(s.entry("2026-11-10", trip=t, t="88", e="236.4", desc="拜访客户"))
    return s


def local_grouping() -> Scenario:
    s = Scenario("本地同客户同天合并、不同天分行、首尾空格", ["2026-11"])
    s.att(s.entry("2026-11-12", client="甲科技公司", t="35", desc="打车"))
    s.att(s.entry("2026-11-12", client=" 甲科技公司  ", e="420", desc="午餐"))
    s.entry("2026-11-12", client="乙贸易公司", t="18")
    s.att(s.entry("2026-11-13", client="甲科技公司", t="40", desc="打车"))
    s.entry("2026-11-13", client="甲科技公司 ", o="12.5", desc="打车")
    return s


def cross_month() -> Scenario:
    s = Scenario("跨月行程，出发月和返回月各看一次", ["2026-10", "2026-11"])
    t = s.trip("杭州", "2026-10-30", "2026-11-02")
    s.att(s.entry("2026-10-28", trip=t, t="210", desc="提前买的机票"))
    s.att(s.entry("2026-10-30", trip=t, lo="388", desc="住宿"))
    s.att(s.entry("2026-11-02", trip=t, t="96.5", desc="返程高铁"))
    s.entry("2026-11-05", client="丙咨询公司", e="150", desc="茶歇")
    return s


def cross_month_return_month_empty() -> Scenario:
    s = Scenario("跨月行程返回月无记账只补一行", ["2026-10", "2026-11"])
    t = s.trip("南京", "2026-10-29", "2026-11-03")
    s.att(s.entry("2026-10-29", trip=t, t="120", lo="600", desc="高铁、住宿"))
    s.entry("2026-11-01", client="丁物流公司", t="25", desc="打车")
    s.entry("2026-11-20", client="丁物流公司", e="300", desc="晚餐")
    return s


def three_months() -> Scenario:
    s = Scenario("跨三个月", ["2026-10", "2026-11", "2026-12"])
    t = s.trip("成都", "2026-10-30", "2026-12-02")
    s.att(s.entry("2026-10-30", trip=t, t="1280", desc="机票"))
    s.att(s.entry("2026-11-15", trip=t, lo="2400", desc="住宿"))
    s.entry("2026-12-05", client="戊餐饮公司", e="88", desc="工作餐")
    return s


def dedupe_and_zero() -> Scenario:
    s = Scenario("摘要重复去重、类别为 0", ["2026-11"])
    t = s.trip("上海", "2026-11-16", "2026-11-18")
    s.entry("2026-11-16", trip=t, t="45", lo="0", desc="地铁")
    s.entry("2026-11-16", trip=t, t="30", desc="地铁")
    s.entry("2026-11-17", trip=t, e="0.5", desc="  地铁 ")
    s.entry("2026-11-17", trip=t, t="12", desc="")
    s.entry("2026-11-18", trip=t, o="0.01", desc="复印")
    s.entry("2026-11-19", client="己公司", t="0.05", desc="停车")
    return s


def only_other_vouchers() -> Scenario:
    s = Scenario("只有其他凭证没有发票", ["2026-11"])
    t = s.trip("常州", "2026-11-20", "2026-11-21")
    s.att(s.entry("2026-11-20", trip=t, t="60", desc="过路费"), "other")
    s.att(s.entry("2026-11-21", client="庚公司", e="200", desc="午餐"), "other")
    return s


def kind_switch() -> Scenario:
    s = Scenario("附件类型切换", ["2026-11"])
    t = s.trip("宁波", "2026-11-22", "2026-11-24")
    e1 = s.entry("2026-11-22", trip=t, t="230", desc="高铁")
    s.att(e1)
    s.att(e1, "other")
    s.att(s.entry("2026-11-23", trip=t, lo="520", desc="住宿"))
    return s


def _many_local_rows(name: str, n: int) -> Scenario:
    s = Scenario(name, ["2026-11"])
    for i in range(n):
        day = 1 + i // 2
        eid = s.entry(
            f"2026-11-{day:02d}", client=f"客户{i + 1:02d}", t=f"{10 + i}.5", e=f"{i * 3}", desc=f"拜访{i + 1}"
        )
        s.att(eid)
        if i % 3 == 0:
            s.att(eid, "other")
    return s


def exactly_21_rows() -> Scenario:
    return _many_local_rows("正好 21 行", 21)


def rows_22() -> Scenario:
    return _many_local_rows("22 行", 22)


def xml_special_chars() -> Scenario:
    s = Scenario(
        '地区、摘要里含 < > & " 和文件名非法字符', ["2026-11"], header=Header("李&<雷>", '研发"部"', '备注 <a> & "b"')
    )
    t = s.trip('上海<浦东>&"新区"', "2026-11-25", "2026-11-26")
    s.att(s.entry("2026-11-25", trip=t, t="66", desc='票 & 餐 <早> "晚"'))
    s.att(s.entry("2026-11-26", client='客户/A:B*C?"D"<E>|F', e="99", desc="a<b>c"))
    return s


def no_entries_only_cross_subsidy() -> Scenario:
    s = Scenario("本月无记账但有跨月补贴", ["2026-12"])
    t = s.trip("合肥", "2026-11-28", "2026-12-01")
    s.att(s.entry("2026-11-28", trip=t, t="180", desc="高铁"))
    return s


def subsidy_row_at_row_15() -> Scenario:
    """新版第 15 行（第 12 行明细）正好是「跨月行程补贴」行；原版把它追加在最后，第 15 行是一笔本地交通费。
    行程地点带首尾空格（原版 add_trip 会 strip）。行按录入先后排（黄总 12/4，推翻 D1）：行程在前 11 笔本地记账
    之后才录，补贴行才落在第 12 行明细。"""
    s = Scenario("第 15 行是补贴行、地点带空格", ["2026-11"])
    for i in range(11):
        s.att(s.entry(f"2026-11-{1 + i:02d}", client=f"客户{i + 1:02d}", t=f"{20 + i}", desc="打车"))
    t = s.trip("  嘉兴 ", "2026-10-28", "2026-11-12")
    s.entry("2026-10-28", trip=t, t="99", desc="去程")
    for i in range(4):
        s.entry(f"2026-11-{13 + i:02d}", client=f"客户{i + 1:02d}", t=f"{50 + i}.5", o="3", desc="打车")
    return s


ALL = [
    multi_day_trip,
    same_day_trip,
    local_grouping,
    cross_month,
    cross_month_return_month_empty,
    three_months,
    dedupe_and_zero,
    only_other_vouchers,
    kind_switch,
    exactly_21_rows,
    rows_22,
    xml_special_chars,
    no_entries_only_cross_subsidy,
    subsidy_row_at_row_15,
]
