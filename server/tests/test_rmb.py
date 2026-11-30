"""模板 C28 口径的人民币大写对照表（plan.md L1、3.3）。期望值按公式语义推出，待真实 Excel / WPS 核对
（docs/device-checklist.md PR3）。"""

from decimal import Decimal as D

import pytest

from app.export.rmb import dbnum2_integer, upper_xlsx_template

TABLE = [
    ("0", ""),
    ("0.00", ""),
    ("0.01", "壹分"),
    ("0.05", "伍分"),
    ("0.1", "壹角整"),
    ("0.5", "伍角整"),
    ("0.55", "伍角伍分"),
    ("1", "壹元整"),
    ("1.05", "壹元零伍分"),
    ("10", "壹拾元整"),
    ("15", "壹拾伍元整"),
    ("100.1", "壹佰元壹角整"),
    ("101", "壹佰零壹元整"),
    ("110", "壹佰壹拾元整"),
    ("418", "肆佰壹拾捌元整"),
    ("418.05", "肆佰壹拾捌元零伍分"),
    ("418.5", "肆佰壹拾捌元伍角整"),
    ("418.50", "肆佰壹拾捌元伍角整"),
    ("418.55", "肆佰壹拾捌元伍角伍分"),
    ("1001", "壹仟零壹元整"),
    ("1010", "壹仟零壹拾元整"),
    ("5266", "伍仟贰佰陆拾陆元整"),
    ("10000", "壹万元整"),
    ("10010", "壹万零壹拾元整"),
    ("10100", "壹万零壹佰元整"),
    ("11000", "壹万壹仟元整"),
    ("100000.01", "壹拾万元零壹分"),
    ("1000100", "壹佰万零壹佰元整"),
    ("1010000", "壹佰零壹万元整"),
    ("100010000", "壹亿零壹万元整"),
    ("123456789.12", "壹亿贰仟叁佰肆拾伍万陆仟柒佰捌拾玖元壹角贰分"),
    ("-418.5", "负肆佰壹拾捌元伍角整"),
    ("418.505", "肆佰壹拾捌元伍角壹分"),  # 先四舍五入到分
]


@pytest.mark.parametrize(("amount", "expected"), TABLE)
def test_upper_xlsx_template(amount, expected):
    assert upper_xlsx_template(D(amount)) == expected


def test_rejects_float_and_nonpositive_integer():
    with pytest.raises(TypeError):
        upper_xlsx_template(418.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        dbnum2_integer(0)
