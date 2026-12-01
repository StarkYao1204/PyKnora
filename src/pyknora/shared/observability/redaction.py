"""密钥、正文、Cookie 脱敏规则。

structlog processor：对敏感字段（api_key/password/token/cookie/正文/完整模型
输入）做掩码，避免进入日志（00 §4、02 §1 敏感性分级）。
"""

from __future__ import annotations

from typing import Any

# 命中即整值替换为 <redacted> 的字段名（统一按下划线比较）。
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "api_key_ciphertext",
        "password",
        "password_hash",
        "token",
        "csrf_token",
        "session_token",
        "token_hash",
        "cookie",
        "authorization",
        "set_cookie",
        "master_key",
        "secret",
        "credential",
    }
)

# 正文类字段：保留长度信息，内容整体掩码。
_CONTENT_KEYS = frozenset({"text", "content", "body", "question", "answer", "excerpt"})

_REDACTED = "<redacted>"


def redact_value(key: str, value: Any) -> Any:
    """按字段名脱敏单个键值。"""
    normalized = key.lower().replace("-", "_")
    if normalized in _SENSITIVE_KEYS:
        return _REDACTED
    if normalized in _CONTENT_KEYS and isinstance(value, str):
        return f"<content:{len(value)}>"
    return value


def redact_record(event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor：逐字段脱敏。"""
    return {key: redact_value(key, value) for key, value in event_dict.items()}
