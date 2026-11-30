"""口令：argon2id，内存参数调低到 19 MiB（plan.md 技术栈「鉴权」）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 8
MAX_LENGTH = 128

_hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
# 每次算哈希要 19 MiB：全进程只用 2 个专门的线程算（多了排队），刷登录时内存封顶在 ~40 MiB（容器上限 256 MB）。
# 只在这 2 个线程上分配：glibc 每个线程有自己的 malloc arena，若在请求线程（最多 40 个）上各算一次，
# 释放的 19 MiB 会留在各自的 arena 里不还给系统，几十个线程就把容器撑爆（image 工作流的登录压测实测）。
# 调用方都在数据库事务外面算（先算好再进事务写），排队时不占数据库连接。
MAX_CONCURRENT = 2
_pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENT, thread_name_prefix="argon2")
# 手机号不存在、还没设密码时也算一次哈希，响应时间和「密码错」差不多，不能借耗时试探账号是否存在
_DUMMY_HASH = _hasher.hash("not-a-real-password-0000")


def hash_password(password: str) -> str:
    return _pool.submit(lambda: _hasher.hash(password)).result()


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        _verify(_DUMMY_HASH, password)
        return False
    return _verify(password_hash, password)


def _verify(h: str, password: str) -> bool:
    try:
        return _pool.submit(lambda: _hasher.verify(h, password)).result()
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def check_policy(password: str) -> str | None:
    """不合规时返回提示文字。"""
    if len(password) < MIN_LENGTH:
        return f"密码至少 {MIN_LENGTH} 位"
    if len(password) > MAX_LENGTH:
        return f"密码最多 {MAX_LENGTH} 位"
    return None
