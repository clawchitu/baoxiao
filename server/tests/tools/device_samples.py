"""生成 PR3、PR4 真机核对用的文件（docs/device-checklist.md）。数据全部虚构。

    cd server && uv run python -m tests.tools.device_samples /tmp/bx-device

- `样例_带缓存值.xlsx`：正常导出（黄金样本「单个行程多天多类别」）。
- `样例_不带缓存值.xlsx`：同一份，合计、总计、大写的缓存值清空（模板原样），确认手机预览确实不重算（L1）。
- `大写_<金额>.xlsx`：只有一行、合计等于对照表里的金额，核对 C28 大写。
- `车补单_样例.docx`：用虚构样例的数据填模板（张三、11.3-4 无锡-苏州 137 公里，205.5 元），对着
  `reference/car/车补单_虚构样例.docx` 看。
- `车补单_13行.docx`：13 行常规数据，应是一页。
- `车补单_20行.docx`：20 行，表格跨页。
- `车补单_工作内容20字.docx`：一行工作内容 20 字，应换行显示完整。
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

from app.export.docx import fill_car_docx
from app.export.xlsx import fill_xlsx
from app.rules import Header, Row, Sheet, build_sheets
from tests.golden import car, scenarios
from tests.golden.original import TEMPLATE
from tests.test_libreoffice import clear_cache
from tests.test_rmb import TABLE


def write_car_samples(out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    tpl = car.TEMPLATE.read_bytes()
    files = {
        "车补单_样例.docx": car.SAMPLE_ROWS,
        "车补单_13行.docx": car.regular_rows(13),
        "车补单_20行.docx": car.regular_rows(20),
        "车补单_工作内容20字.docx": car.long_work_row(),
    }
    for name, rows in files.items():
        (out / name).write_bytes(fill_car_docx(tpl, car.SAMPLE_HEADER, rows, car.SAMPLE_RATE, car.SAMPLE_TODAY))
    return list(files)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tpl = TEMPLATE.read_bytes()
    sc = scenarios.multi_day_trip()
    [sheet] = build_sheets("2026-11", sc.trips, sc.entries, sc.attachments)
    data = fill_xlsx(tpl, sheet, sc.header, scenarios.TODAY)
    (out / "样例_带缓存值.xlsx").write_bytes(data)
    (out / "样例_不带缓存值.xlsx").write_bytes(clear_cache(data))
    for amount, expected in TABLE:
        v = Decimal(amount)
        if v <= 0 or v != v.quantize(Decimal("0.01")):
            continue
        row = Row("local", "核对大写", "12.3", expected, v, Decimal(0), Decimal(0), Decimal(0), Decimal(0), (), 0)
        (out / f"大写_{amount}.xlsx").write_bytes(
            fill_xlsx(tpl, Sheet("2026-12", 1, (row,)), Header("王小明", "市场部"), scenarios.TODAY)
        )
    write_car_samples(out)
    print(f"写到 {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/bx-device"))
