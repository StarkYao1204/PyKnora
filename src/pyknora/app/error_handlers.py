"""DomainError 与请求校验错误 → 统一 HTTP 包络。

错误响应统一为 {"error": ApiError, "request_id": UUID}，上游原始错误不进入响应。
"""

from __future__ import annotations

import uuid

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from pyknora.app.request_context import request_id_of
from pyknora.contracts.errors import ApiError, DomainError, ErrorEnvelope, FieldError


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


async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    field_errors: list[FieldError] = []
    for item in exc.errors():
        location = item.get("loc") or ()
        parts = (
            location[1:]
            if location and location[0] in {"body", "query", "path"}
            else location
        )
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


def register_error_handlers(app: object) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
