"""主密钥版本与 API Key 加解密。

信封加密：主密钥经 SHA-256 派生为 32 字节 AES-256 密钥，每条记录用随机
96-bit IV 做 AES-GCM，密文携带 key_version 与认证标签，格式
`v{version}.{iv_b64}.{ct_b64}`（ct 末尾已含 16 字节 tag）。
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def derive_master_key(raw: str) -> bytes:
    """把部署主密钥字符串派生为 32 字节 AES-256 密钥。

    主密钥缺失时抛 ValueError——调用方（生产核验 / 测试装配）负责保证非空，
    避免空串静默降级为弱密钥。
    """
    if not raw:
        raise ValueError("MASTER_KEY 未配置，无法派生加密密钥")
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_secret(plaintext: str, master_key: bytes, key_version: int) -> str:
    """加密明文，返回带版本与认证标签的信封字符串。"""
    iv = os.urandom(12)
    aead = AESGCM(master_key)
    ciphertext = aead.encrypt(iv, plaintext.encode("utf-8"), None)
    return _encode_envelope(key_version, iv, ciphertext)


def decrypt_secret(envelope: str, master_key: bytes, key_version: int) -> str:
    """解密封装字符串；版本不符或认证失败抛 ValueError。"""
    parsed_version, iv, ciphertext = _parse_envelope(envelope)
    if parsed_version != key_version:
        raise ValueError("密钥版本不匹配，无法解密")
    aead = AESGCM(master_key)
    try:
        plaintext = aead.decrypt(iv, ciphertext, None)
    except Exception as exc:
        raise ValueError("密钥解密失败：密文损坏或主密钥不匹配") from exc
    return plaintext.decode("utf-8")


def _encode_envelope(key_version: int, iv: bytes, ciphertext: bytes) -> str:
    iv_b64 = base64.urlsafe_b64encode(iv).decode("ascii")
    ct_b64 = base64.urlsafe_b64encode(ciphertext).decode("ascii")
    return f"v{key_version}.{iv_b64}.{ct_b64}"


def _parse_envelope(envelope: str) -> tuple[int, bytes, bytes]:
    try:
        head, iv_b64, ct_b64 = envelope.split(".")
    except ValueError as exc:
        raise ValueError("密文格式非法") from exc
    if not head.startswith("v") or not head[1:].isdigit():
        raise ValueError("密文格式非法：缺少合法版本前缀")
    try:
        iv = base64.urlsafe_b64decode(iv_b64.encode("ascii"))
        ciphertext = base64.urlsafe_b64decode(ct_b64.encode("ascii"))
    except Exception as exc:
        raise ValueError("密文格式非法：Base64 解码失败") from exc
    return int(head[1:]), iv, ciphertext
