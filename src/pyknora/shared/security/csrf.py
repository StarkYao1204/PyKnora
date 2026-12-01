"""CSRF 令牌签发与轮换。

令牌用 secrets 生成高强度随机串；比较用常量时间。令牌与会话的绑定、登录后
轮换在 identity 会话层完成（S-A2），这里只提供可复用的生成与比较原语。
"""

from __future__ import annotations

import secrets
from hmac import compare_digest


def generate_csrf_token() -> str:
    """生成 256 位熵的 URL 安全令牌。"""
    return secrets.token_urlsafe(32)


def csrf_tokens_equal(expected: str, provided: str) -> bool:
    """常量时间比较，防止时序侧信道。"""
    return compare_digest(expected, provided)
