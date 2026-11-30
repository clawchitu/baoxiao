"""两份模板的位置：生产镜像里是 TEMPLATES_DIR=/app/templates（Dockerfile），开发和测试时是仓库根目录的 templates/。"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

XLSX_TEMPLATE = "科希家报销单模板.xlsx"
DOCX_TEMPLATE = "车补报销单模板.docx"


def templates_dir() -> Path:
    raw = os.environ.get("TEMPLATES_DIR")
    return Path(raw) if raw else Path(__file__).resolve().parents[3] / "templates"


@cache
def _read(path: str) -> bytes:
    return Path(path).read_bytes()


def xlsx_template() -> bytes:
    return _read(str(templates_dir() / XLSX_TEMPLATE))


def docx_template() -> bytes:
    return _read(str(templates_dir() / DOCX_TEMPLATE))
