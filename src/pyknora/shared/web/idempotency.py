"""幂等键与请求指纹。

01 §1：上传、批量重试/删除、URL 提交/确认、版本启用、问答提交携带
Idempotency-Key；同租户、用户、路由和请求指纹复用同一结果。这里提供指纹
计算与请求体指纹原语；结果的持久化复用在 S-A2/S-A4 落地。
"""

from __future__ import annotations

import hashlib
import uuid

IDEMPOTENCY_HEADER = "Idempotency-Key"


def payload_fingerprint(payload_bytes: bytes) -> str:
    """请求体内容哈希（含文件时用内容哈希，见 01 §1 文件指纹）。"""
    return hashlib.sha256(payload_bytes).hexdigest()


def build_fingerprint(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    route: str,
    payload_bytes: bytes,
) -> str:
    """按 (租户, 用户, 路由, 请求体指纹) 计算幂等指纹。"""
    digest = hashlib.sha256()
    for part in (str(workspace_id), str(user_id), route):
        digest.update(part.encode("utf-8"))
        digest.update(b"\x00")
    digest.update(payload_bytes)
    return digest.hexdigest()
