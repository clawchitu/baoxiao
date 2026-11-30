"""reference/ 和 templates/ 里的文件必须和原始文件逐字节一致（plan.md PR1 验收）。"""

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read_sums(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split("  ", 1)
            out[name] = digest
    return out


def test_v13_reference_matches_originals():
    base = ROOT / "reference" / "v13"
    sums = read_sums(base / "SHA256SUMS")
    assert len(sums) == 6
    for name, digest in sums.items():
        assert sha256(base / name) == digest, name


def test_car_sample_checksum():
    base = ROOT / "reference" / "car"
    sums = read_sums(base / "SHA256SUMS")
    assert len(sums) == 1
    for name, digest in sums.items():
        assert sha256(base / name) == digest, name


def test_production_template_is_original():
    tpl = ROOT / "templates" / "科希家报销单模板.xlsx"
    assert sha256(tpl) == "bbd6eeaecd6286dfd4f0bd1cbe72e8f53af9e3c2ad2a5eac760e74b49b7edf7d"
