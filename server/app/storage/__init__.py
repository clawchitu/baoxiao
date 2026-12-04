"""附件存储（plan.md O2：只留「存、取、删」三个方法，磁盘实现）。

- 目录 `FILES_DIR`（生产 /data/files，在 Web 根之外），只能经过带鉴权的接口读。
- 存储位置（key）`u/<user_id>/<yyyy>/<mm>/<uuid>.<ext>` 由服务端生成（`new_key`），不由用户输入拼出；
  附件只会是 jpg/png/webp/pdf/ofd（按文件头认），结算存档的产物是 xlsx/docx/zip（PR-D，存进去就不再改）；
  三个方法都先用 `check_key` 核对格式，再确认解析后的路径仍在根目录里，防路径穿越。
- 上传先流式写进 `FILES_DIR/tmp/` 下的临时文件（`temp_path`），校验通过后 `put` 原子地挪到正式位置。
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)
STALE_PART_SECONDS = 24 * 3600

EXTS = ("jpg", "png", "webp", "pdf", "ofd", "xlsx", "docx", "zip")
KEY_RE = re.compile(
    r"^u/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/[0-9]{4}/(0[1-9]|1[0-2])/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(" + "|".join(EXTS) + r")$"
)


class BadKey(ValueError):
    pass


def check_key(key: str) -> str:
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise BadKey(f"存储位置格式不对：{key!r}")
    return key


def new_key(user_id: uuid.UUID, now: dt.datetime, ext: str) -> str:
    if ext not in EXTS:
        raise BadKey(f"不支持的扩展名：{ext!r}")
    return check_key(f"u/{user_id}/{now.year:04d}/{now.month:02d}/{uuid.uuid4()}.{ext}")


class Storage(Protocol):
    def put(self, key: str, src: Path) -> None:
        """把本机临时文件 `src`（`temp_path` 给的）存到 `key`，`src` 随之消失。"""

    def get(self, key: str) -> Path:
        """`key` 对应的本机文件路径；不存在抛 FileNotFoundError。"""

    def delete(self, key: str) -> None:
        """删掉 `key`；本来就不存在的不报错。"""


class DiskStorage:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        check_key(key)
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise BadKey(f"存储位置越界：{key!r}")
        return p

    def temp_path(self) -> Path:
        """上传过程中的临时文件位置（和正式位置同一个文件系统，`put` 用 rename 原子挪过去）。

        顺手删掉一天前的 `.part`：进程在上传中途被杀（比如超内存）时留下的半截文件；还有电子发票识别
        （app/invoice.py）中途被杀留下的 `tmp*` 临时目录。"""
        d = self.root / "tmp"
        d.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - STALE_PART_SECONDS
        for p in d.glob("*.part"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
            except OSError:
                pass
        for p in d.glob("tmp*"):
            try:
                if p.is_dir() and p.stat().st_mtime < cutoff:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
        return d / f"{uuid.uuid4()}.part"

    def put(self, key: str, src: Path) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            raise FileExistsError(key)
        os.replace(src, dst)
        # 目录项也落盘：返回成功之后断电，文件不会凭空消失
        fd = os.open(dst.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def get(self, key: str) -> Path:
        p = self._path(key)
        if not p.is_file():
            raise FileNotFoundError(key)
        return p

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


def files_dir() -> Path:
    raw = os.environ.get("FILES_DIR")
    if not raw:
        raise RuntimeError("没有设 FILES_DIR（附件目录）")
    return Path(raw)


def storage() -> DiskStorage:
    """当前的存储（每次按 FILES_DIR 现取，测试里可以 monkeypatch 环境变量）。"""
    return DiskStorage(files_dir())


def remove_files(keys: list[str]) -> None:
    """数据库里的行已经删掉并提交之后再删文件（先删文件再提交失败，就会留下指向空文件的附件）。
    删不掉的只记日志：多出来的孤儿文件不丢数据，备份脚本照常同步。"""
    keys = [k for k in keys if k]  # 还没传完的附件（uploading）没有文件
    if not keys:
        return
    st = storage()
    for k in keys:
        try:
            st.delete(k)
        except (OSError, BadKey):
            log.exception("附件文件删除失败：%s", k)
