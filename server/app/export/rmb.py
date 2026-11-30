"""人民币大写。

`upper_xlsx_template`：主报销单模板 C28 公式的口径（plan.md L1），算出来写进公式的缓存值：

    IF(D25=0,"",IF(D25>-0.5%,,"负")&TEXT(INT(ABS(D25)),"[dbnum2]G/通用格式元;;")
    &SUBSTITUTE(SUBSTITUTE(TEXT(RIGHT(DOLLAR(D25),2),"[dbnum2]0角0分;;整"),"零角",IF(D25^2<1,,"零")),"零分","整"))

例：418.50 → 肆佰壹拾捌元伍角整；418.05 → 肆佰壹拾捌元零伍分；418 → 肆佰壹拾捌元整；0.05 → 伍分。
车补单（PR4）的口径不同，不在这里。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_SMALL_UNITS = ("仟", "佰", "拾", "")
_BIG_UNITS = ("", "万", "亿", "万亿")


def _group(n: int) -> str:
    """0 < n < 10000 的读法：中间连续的零读一个「零」，末尾的零不读。"""
    out = []
    pending_zero = False
    for digit, unit in zip(f"{n:04d}", _SMALL_UNITS, strict=True):
        if digit == "0":
            if out:
                pending_zero = True
            continue
        if pending_zero:
            out.append("零")
            pending_zero = False
        out.append(_DIGITS[int(digit)] + unit)
    return "".join(out)


def dbnum2_integer(n: int) -> str:
    """Excel `[dbnum2]G/通用格式` 对正整数的读法（大写数字，十位开头也写「壹拾」）。"""
    if n <= 0:
        raise ValueError("只处理正整数")
    groups = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    if len(groups) > len(_BIG_UNITS):
        raise ValueError("金额太大")
    out = []
    pending_zero = False
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if g == 0:
            pending_zero = bool(out)
            continue
        if out and (pending_zero or g < 1000):
            out.append("零")
        out.append(_group(g) + _BIG_UNITS[i])
        pending_zero = False
    return "".join(out)


def upper_xlsx_template(amount: Decimal) -> str:
    if not isinstance(amount, Decimal):
        raise TypeError("金额必须是 Decimal")
    v = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if v == 0:
        return ""
    sign = "负" if v < 0 else ""  # D25>-0.5% 时不加；v 已经是两位小数
    a = abs(v)
    yuan = int(a)
    cents = int((a - yuan) * 100)
    head = dbnum2_integer(yuan) + "元" if yuan else ""
    # TEXT(RIGHT(DOLLAR(x),2),"[dbnum2]0角0分;;整")：角分两位；为 0 时是「整」
    if cents == 0:
        tail = "整"
    else:
        tail = _DIGITS[cents // 10] + "角" + _DIGITS[cents % 10] + "分"
        tail = tail.replace("零角", "零" if a * a >= 1 else "")
        tail = tail.replace("零分", "整")
    return sign + head + tail
