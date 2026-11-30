"""规则核心的输入输出数据类（不依赖数据库）。金额一律 Decimal，不收浮点。"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

ZERO = Decimal("0")
CENT = Decimal("0.01")

EntryMode = Literal["trip", "local"]
AttachmentKind = Literal["invoice", "other", "nav"]
RowKind = Literal["trip", "local", "subsidy_only"]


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

    def __post_init__(self) -> None:
        # 地点去首尾空格（和原版 add_trip 的 strip、本地客户名一致）；空的拒绝
        region = (self.region or "").strip()
        if not region:
            raise ValueError("请填出差地点")
        object.__setattr__(self, "region", region)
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

    @property
    def subtotal(self) -> Decimal:
        return self.transport + self.lodging + self.entertain + self.office + self.subsidy


@dataclass(frozen=True)
class Sheet:
    """一张报销单（最多 21 行）。单据张数只数这一张上的行所含记账的发票。"""

    month: str
    index: int  # 从 1 起
    rows: tuple[Row, ...]

    @property
    def invoice_count(self) -> int:
        return sum(r.invoice_count for r in self.rows)

    @property
    def filename(self) -> str:
        suffix = "" if self.index == 1 else f"_{self.index}"
        return f"科希家报销单_{self.month}{suffix}.xlsx"
