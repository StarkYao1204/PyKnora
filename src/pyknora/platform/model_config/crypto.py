"""API Key 的信封加密与掩码适配。

薄封装 shared/security/envelope.py：创建配置时把明文 api_key 加密为
ciphertext，同时生成用于展示的掩码。掩码规则：长度 > 6 时保留前 3 与后 3、
中间以 *** 占位；否则整体掩为 ***。明文密钥只在创建时出现一次，之后仅以
密文落库、以掩码返回（02 §2.3、01 §2.2）。
"""

from __future__ import annotations

from pyknora.shared.security.envelope import encrypt_secret


def mask_api_key(api_key: str) -> str:
    """生成 API Key 掩码；长度不超过 6 的密钥整体掩为 ***。"""
    if len(api_key) <= 6:
        return "***"
    return f"{api_key[:3]}***{api_key[-3:]}"


def encrypt_api_key(
    api_key: str, master_key: bytes, key_version: int
) -> tuple[str, str]:
    """加密 API Key，返回 (ciphertext, masked)。"""
    ciphertext = encrypt_secret(api_key, master_key, key_version)
    return ciphertext, mask_api_key(api_key)
