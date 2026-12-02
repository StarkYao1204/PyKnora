"""DomainError 便捷构造器与错误包络。

统一用 contracts.errors.DomainError 承载领域错误；这里提供按错误码分类的
便捷构造，避免各 service 反复拼 DomainError(ErrorCode.XXX, ...)。HTTP 响应
包络仍在 app/error_handlers.py 组装，本模块只负责「构造」。
"""

from __future__ import annotations

import uuid
from typing import Any

from pyknora.contracts.errors import DomainError, ErrorEnvelope


def forbidden(
    message: str = "无权访问该资源。", *, details: dict[str, Any] | None = None
) -> DomainError:
    """跨租户或越权统一 403；文案不泄露资源详情。"""
    return DomainError("FORBIDDEN", message, details=details)


def not_found(message: str = "资源不存在。") -> DomainError:
    return DomainError("NOT_FOUND", message)


def conflict(code: str, message: str, *, details: dict[str, Any] | None = None) -> DomainError:
    """409 类错误（KB_NAME_CONFLICT / IDEMPOTENCY_CONFLICT / INVALID_STATE 等）。"""
    return DomainError(code, message, details=details)


def invalid_state(message: str = "当前状态不允许该操作。") -> DomainError:
    return DomainError("INVALID_STATE", message)


def invalid_request(message: str = "请求参数不合法。") -> DomainError:
    return DomainError("INVALID_REQUEST", message)


def session_required(message: str = "请先登录。") -> DomainError:
    return DomainError("SESSION_REQUIRED", message)


def invalid_credentials(message: str = "用户名或密码错误。") -> DomainError:
    return DomainError("INVALID_CREDENTIALS", message)


def csrf_invalid(message: str = "CSRF 校验失败。") -> DomainError:
    return DomainError("CSRF_INVALID", message)


def rate_limited(
    retry_after_ms: int | None = None, message: str = "请求过于频繁，请稍后再试。"
) -> DomainError:
    """429 限流；details 仅保留白名单字段 retry_after_ms。"""
    details = {"retry_after_ms": retry_after_ms} if retry_after_ms is not None else None
    return DomainError("RATE_LIMITED", message, details=details)


def to_envelope(exc: DomainError, request_id: uuid.UUID) -> ErrorEnvelope:
    """把 DomainError 组装为标准错误包络（含 request_id）。"""
    return ErrorEnvelope(error=exc.to_api_error(), request_id=request_id)
