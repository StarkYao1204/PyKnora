"""DomainError 与请求校验错误 → 统一 HTTP 包络。

错误响应统一为 {"error": ApiError, "request_id": UUID}，上游原始错误不进入响应。
未预期异常同样按这个包络返回 500：前端拿得到 request_id 与可展示的文案，
内部细节（堆栈、SQL、主机名）只进服务端日志。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from pyknora.contracts.errors import ApiError, DomainError, ErrorEnvelope, FieldError
from pyknora.shared.web.request_context import request_id_of

logger = logging.getLogger(__name__)


def _error_response(
    error: ApiError,
    request_id: uuid.UUID,
    status: int,
    field_errors: list[FieldError] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=error,
        request_id=request_id,
        field_errors=field_errors,
    )
    return JSONResponse(
        status_code=status,
        content=envelope.model_dump(mode="json", exclude_none=True),
    )


async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    return _error_response(exc.to_api_error(), request_id_of(request), exc.status)


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    field_errors: list[FieldError] = []
    for item in exc.errors():
        location = item.get("loc") or ()
        parts = location[1:] if location and location[0] in {"body", "query", "path"} else location
        field_errors.append(
            FieldError(
                field=".".join(str(part) for part in parts),
                message=str(item.get("msg", "")),
            )
        )
    return _error_response(
        ApiError(code="INVALID_REQUEST", message="请求参数不合法。", retryable=False),
        request_id_of(request),
        422,
        field_errors,
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """未预期异常：记完整堆栈，对外只给固定文案与 request_id。"""
    rid = request_id_of(request)
    logger.error(
        "未处理异常：request_id=%s method=%s path=%s",
        rid,
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return _error_response(
        ApiError(code="INTERNAL_ERROR", message="服务内部错误，请稍后重试。", retryable=True),
        rid,
        500,
    )


def register_error_handlers(app: object) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
