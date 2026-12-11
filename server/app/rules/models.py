"""规则核心的输入输出数据类（不依赖数据库）。金额一律 Decimal，不收浮点。"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

ZERO = Decimal("0")
CENT = Decimal("0.01")
KM_STEP = Decimal("0.1")

EntryMode = Literal["trip", "local"]
AttachmentKind = Literal["invoice", "other", "nav"]
RowKind = Literal["trip", "local", "subsidy_only"]
# 报销单「摘要」的排法（黄总 12/11，PR-T）：
# - legacy：一个行程一行，摘要去重后用「、」连起来（原版 v13 的样子，黄金样本比对用）；
# - merged：方案 A，行程名一行 + 每条摘要一行，地区、日期、金额几列都按行数纵向合并，金额只写一次行程总额；
# - lines：方案 B（黄总 12/11 定），行程名一行 + 每条摘要一行，只有地区纵向合并；日期第一行写行程起止、
#   下面每行写自己那天；金额每行各记各的，行程名那行记没写摘要的那几笔和出差补助。
Layout = Literal["legacy", "merged", "lines"]


def _check_amount(name: str, v: object) -> None:
    if not isinstance(v, Decimal):
        raise TypeError(f"{name} 必须是 Decimal，收到 {type(v).__name__}")
    if not v.is_finite() or v < 0:
        raise ValueError(f"{name} 必须是不小于 0 的有限数：{v}")
    if v != v.quantize(CENT):
        raise ValueError(f"{name} 最多两位小数：{v}")


@dataclass(frozen=True)
class Trip:
    id: str
    region: str
    start_date: dt.date
    end_date: dt.date
    created_at: dt.datetime
    # 选填的行程摘要（PR-U，黄总 12/11）：展开排法下写在这个行程第一行的摘要格
    summary: str = ""

    def __post_init__(self) -> None:
        # 地点去首尾空格（和原版 add_trip 的 strip、本地客户名一致）；空的拒绝
        region = (self.region or "").strip()
        if not region:
            raise ValueError("请填出差地点")
        object.__setattr__(self, "region", region)
        object.__setattr__(self, "summary", (self.summary or "").strip())
        if self.end_date < self.start_date:
            raise ValueError("返回日期不能早于出发日期")


@dataclass(frozen=True)
class Entry:
    """一次「记一笔」：一行带 4 个金额（design.md 第 3 节 entries）。"""

    id: str
    mode: EntryMode
    date: dt.date
    created_at: dt.datetime
    trip_id: str | None = None
    client: str | None = None
    amt_transport: Decimal = ZERO
    amt_lodging: Decimal = ZERO
    amt_entertain: Decimal = ZERO
    amt_office: Decimal = ZERO
    description: str = ""

    def __post_init__(self) -> None:
        if self.mode == "trip":
            if not self.trip_id:
                raise ValueError("出差记账必须挂行程")
        elif self.mode == "local":
            if not (self.client or "").strip():
                raise ValueError("本地记账必须填客户")
        else:
            raise ValueError(f"未知的记账模式：{self.mode}")
        amounts = (self.amt_transport, self.amt_lodging, self.amt_entertain, self.amt_office)
        for name, v in zip(("amt_transport", "amt_lodging", "amt_entertain", "amt_office"), amounts, strict=True):
            _check_amount(name, v)
        if sum(amounts) == 0:
            raise ValueError("请至少填一项大于 0 的金额")


@dataclass(frozen=True)
class Attachment:
    id: str
    kind: AttachmentKind
    entry_id: str | None = None
    car_trip_id: str | None = None


@dataclass(frozen=True)
class Header:
    name: str
    dept: str
    remark: str = ""
    # 「办公费」那列表头（H3）按结算月改的名字（PR-O）；None 或「办公费」= 模板原样不动
    office_label: str | None = None


@dataclass(frozen=True)
class Detail:
    """行程里写了摘要的记账，报销单上占一行（PR-T）。`entry_ids`：这一行包含的记账（按录入先后）——
    同一天同一条摘要的几笔并成一行时有几笔，不并时就一笔（见 rules.settle.MERGE_SAME_DAY_SUMMARY）。"""

    entry_ids: tuple[str, ...]
    date: dt.date
    summary: str
    transport: Decimal
    lodging: Decimal
    entertain: Decimal
    office: Decimal


@dataclass(frozen=True)
class Line:
    """报销单上实际占的一行（PR-T）。`amounts` 是交通、住宿、招待、办公、补助；`amounts`、`date_text` 为 None
    = 被上面合并的格，不写。"""

    summary: str
    amounts: tuple[Decimal, Decimal, Decimal, Decimal, Decimal] | None
    date_text: str | None = None

    @property
    def subtotal(self) -> Decimal | None:
        return None if self.amounts is None else sum(self.amounts, Decimal(0))


@dataclass(frozen=True)
class Row:
    """主报销单的一行（第 4–24 行之一）。四类和补贴为 0 时导出写 `-`。"""

    kind: RowKind
    region: str
    date_text: str
    summary: str
    transport: Decimal
    lodging: Decimal
    entertain: Decimal
    office: Decimal
    subsidy: Decimal
    entry_ids: tuple[str, ...]
    invoice_count: int
    trip_id: str | None = None
    # 出差行（kind="trip"）才有：行程名（「出差长沙」）和写了摘要的那几笔，按日期排好（PR-T）
    title: str = ""
    details: tuple[Detail, ...] = ()
    # 出差行、只含补贴的行才有：行程上填的摘要（PR-U），展开排法下写在第一行的摘要格
    trip_summary: str = ""

    @property
    def subtotal(self) -> Decimal:
        return self.transport + self.lodging + self.entertain + self.office + self.subsidy

    @property
    def amounts(self) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
        return (self.transport, self.lodging, self.entertain, self.office, self.subsidy)


@dataclass(frozen=True)
class Sheet:
    """一张报销单（最多 21 行）。单据张数只数这一张上的行所含记账的发票。"""

    month: str
    index: int  # 从 1 起
    rows: tuple[Row, ...]
    layout: Layout = "legacy"

    @property
    def invoice_count(self) -> int:
        return sum(r.invoice_count for r in self.rows)

    @property
    def filename(self) -> str:
        suffix = "" if self.index == 1 else f"_{self.index}"
        return f"科希家报销单_{self.month}{suffix}.xlsx"


@dataclass(frozen=True)
class CarHeader:
    """车补单表头（「我的」里的四项）。职务、电话没填时不在这里拦（plan.md L6-12，由 PR10 的结算接口拦），
    导出照填空串。"""

    name: str
    dept: str
    title: str
    phone: str


@dataclass(frozen=True)
class CarTrip:
    """一条车补记录（design.md 第 3 节 car_trips，按 plan.md L5 去掉了过路费）。

    `km` 是计费公里数（numeric(8,1)：最多一位小数），手填的按填的算；`round_trip` 只决定「其他说明」开头写
    「往返」还是「单程」，不再翻倍。
    """

    start_date: dt.date
    end_date: dt.date
    origin: str
    destination: str
    km: Decimal
    round_trip: bool = True
    work_content: str = ""
    remark: str = ""

    def __post_init__(self) -> None:
        if self.end_date < self.start_date:
            raise ValueError("结束日期不能早于开始日期")
        if not isinstance(self.km, Decimal):
            raise TypeError(f"km 必须是 Decimal，收到 {type(self.km).__name__}")
        if not self.km.is_finite() or self.km < 0:
            raise ValueError(f"km 必须是不小于 0 的有限数：{self.km}")
        if self.km != self.km.quantize(KM_STEP):
            raise ValueError(f"km 最多一位小数：{self.km}")
