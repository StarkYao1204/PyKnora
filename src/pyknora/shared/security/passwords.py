"""加盐哈希与校验。

用 argon2id 派生口令哈希（OWASP 基线参数）；校验失败统一返回 False 而不抛
异常，避免把「口令不存在」与「口令错误」区分给调用方（用户名枚举防护）。
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# argon2id：时间 3、内存 64MiB、并行 1（argon2-cffi 默认即 OWASP 基线）。
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1)


def hash_password(password: str) -> str:
    """返回 argon2id 编码串，可直接落库（含盐与参数）。"""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """校验口令；哈希损坏或口令不符一律返回 False。"""
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
