"""报销包 zip 里的文件名（D3；PR #8 Opus 建议 5：单个文件名不超过 200 字节）。"""

from __future__ import annotations

import datetime as dt

from app.export import package

DAY = dt.date(2026, 11, 24)
LONG_A = "甲" * 50  # 车补起点、终点最多 50 个字（car.PLACE_MAX）
LONG_B = "乙" * 50


def _nav(origin: str, destination: str, n: int = 1, ext: str = "png") -> list[str]:
    car = package.CarFiles(
        origin=origin,
        destination=destination,
        start_date=DAY,
        files=tuple((f"a{i}", ext, f"k{i}", "0" * 64) for i in range(n)),
    )
    return [f.arcname for f in package.attachment_layout([], [car])]


def _base(arcname: str) -> str:
    folder, base = arcname.split("/")
    assert folder == package.NAV_DIR
    return base


def test_short_places_unchanged():
    assert _nav("无锡", "上海") == ["导航截图/01_无锡-上海_2026-11-24.png"]


def test_fifty_chars_each_cut_to_200_bytes_both_ends_kept():
    names = [_base(a) for a in _nav(LONG_A, LONG_B, n=3, ext="webp")]
    for i, name in enumerate(names, start=1):
        assert len(name.encode("utf-8")) <= package.NAME_MAX_BYTES, name
        assert name.startswith(f"{i:02d}_甲") and name.endswith("_2026-11-24.webp")
        route = name[3 : -len("_2026-11-24.webp")]
        o, d = route.split("-")
        # 两头各留一半（每个汉字 3 字节，不切断半个字）
        assert set(o) == {"甲"} and set(d) == {"乙"} and abs(len(o) - len(d)) <= 1 and len(o) >= 28
    assert len(set(names)) == 3  # 序号保证同一个文件夹里不重名


def test_one_long_end_gets_the_rest():
    name = _base(_nav("无锡", LONG_B)[0])
    assert len(name.encode("utf-8")) <= package.NAME_MAX_BYTES
    assert name.startswith("01_无锡-乙")
    name = _base(_nav(LONG_A, "上海")[0])
    assert len(name.encode("utf-8")) <= package.NAME_MAX_BYTES
    assert name.endswith("-上海_2026-11-24.png") and name.startswith("01_甲")


def test_mixed_width_never_splits_a_character():
    # 1、3、4 字节的字混在一起：截断后仍是合法 UTF-8，且不超过上限
    o = ("a" + "汉" + "😀") * 17
    d = ("😀" + "b" + "字") * 17
    name = _base(_nav(o[:50], d[:50])[0])
    raw = name.encode("utf-8")
    assert len(raw) <= package.NAME_MAX_BYTES
    assert raw.decode("utf-8") == name
