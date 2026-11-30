"""录高德的真实响应给测试用（tests/fixtures/amap/，CI 里不真调高德，plan.md PR13）。

本机有 Web 服务 Key 时跑一次（Key 只从环境变量 AMAP_KEY 读，不写进命令行参数、不打印）：

    AMAP_KEY=… uv run python -m tests.tools.record_amap --geo 无锡 上海 中山路 --drive 无锡 上海

录下来的 JSON 里如果出现 Key 原文，一律换成 ***（高德的响应本来不带 Key，这里再兜一层），
写完再检查一遍文件里没有 Key。只打印地址、候选个数和距离，不打印 URL。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from app import amap

OUT = Path(__file__).resolve().parents[1] / "fixtures" / "amap"


def _fetch(base: str, params: dict) -> dict:
    url = f"{base}?{urlencode({**params, 'key': amap.key()})}"
    for attempt in range(10):
        try:
            raw = amap._open(url, amap.TIMEOUT).decode("utf-8")
            break
        except OSError as exc:
            # 只打异常类型，不打异常文字（可能带 URL）
            print(f"请求失败（{type(exc).__name__}），重试")
            if attempt == 9:
                sys.exit("连不上高德")
            time.sleep(1)
    raw = raw.replace(amap.key(), "***")
    return json.loads(raw)


def _save(name: str, data: dict, index: dict, kind: str, label: str) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if amap.key() in text:
        sys.exit("录下来的内容里有 Key，没写文件")
    (OUT / name).write_text(text, encoding="utf-8")
    index[kind][label] = name


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--geo", nargs="*", default=[])
    p.add_argument("--drive", nargs=2, action="append", default=[], metavar=("ORIGIN", "DEST"))
    args = p.parse_args()
    if not amap.enabled():
        sys.exit("要先设 AMAP_KEY")
    OUT.mkdir(parents=True, exist_ok=True)
    index_path = OUT / "index.json"
    index = json.loads(index_path.read_text("utf-8")) if index_path.exists() else {"geo": {}, "driving": {}}
    first: dict[str, str] = {}
    for address in dict.fromkeys(args.geo + [x for pair in args.drive for x in pair]):
        data = _fetch(amap.GEO_URL, {"address": address, "output": "JSON"})
        _save(f"geo-{len(index['geo']):02d}.json", data, index, "geo", address)
        geos = data.get("geocodes") or []
        if geos:
            first[address] = geos[0]["location"]
        print(f"地理编码 {address}：{len(geos)} 个候选")
        time.sleep(0.4)
    for o, d in args.drive:
        params = {"origin": first[o], "destination": first[d], "extensions": "base"}
        data = _fetch(amap.DRIVING_URL, params)
        label = f"{first[o]}|{first[d]}"
        _save(f"driving-{len(index['driving']):02d}.json", data, index, "driving", label)
        print(f"驾车 {o} → {d}：{data['route']['paths'][0]['distance']} 米")
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
