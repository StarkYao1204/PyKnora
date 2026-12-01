"""请求 ID 的唯一来源：中间件写入，路由与错误处理器读取。

网关可能传来自定义的 X-Request-ID（如 Nginx 的 $request_id），格式不一定是
规范要求的 UUID；这里只采信合法 UUID，其余一律重新生成。
"""

from __future__ import annotations

import uuid

from fastapi import Request

REQUEST_ID_HEADER = "X-Request-ID"


def resolve_request_id(request: Request) -> uuid.UUID:
    """解析请求头；非法或缺失时生成新 UUID。"""
    raw = request.headers.get(REQUEST_ID_HEADER)
    if raw:
        try:
            return uuid.UUID(raw)
        except ValueError:
            pass
    return uuid.uuid4()


def request_id_of(request: Request) -> uuid.UUID:
    """读取中间件写入的请求 ID；无中间件时兜底生成。"""
    rid = getattr(request.state, "request_id", None)
    return rid if isinstance(rid, uuid.UUID) else resolve_request_id(request)
