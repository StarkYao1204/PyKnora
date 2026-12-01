"""Contract error models and DomainError mirror (aligned with 01 §1.1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from pyknora.devtools.compat.loader import resolve_contract_symbol

ERROR_HTTP_STATUS: dict[str, int] = {
    "INVALID_REQUEST": 400,
    "INVALID_CURSOR": 400,
    "URL_INVALID": 400,
    "SESSION_REQUIRED": 401,
    "INVALID_CREDENTIALS": 401,
    "FORBIDDEN": 403,
    "CSRF_INVALID": 403,
    "URL_POLICY_BLOCKED": 403,
    "NOT_FOUND": 404,
    "VERSION_UNAVAILABLE": 410,
    "KB_NAME_CONFLICT": 409,
    "CONFIRMATION_REQUIRED": 409,
    "CONFIRMATION_STALE": 409,
    "INVALID_STATE": 409,
    "IDEMPOTENCY_CONFLICT": 409,
    "STREAM_ALREADY_EXISTS": 409,
    "MODEL_PROBE_REQUIRED": 409,
    "MODEL_MIGRATION_REQUIRED": 409,
    "FILE_TOO_LARGE": 413,
    "UNSUPPORTED_FILE_TYPE": 415,
    "RATE_LIMITED": 429,
    "UPSTREAM_BAD_RESPONSE": 502,
    "UPSTREAM_UNAVAILABLE": 503,
    "UPSTREAM_TIMEOUT": 504,
}


class _ApiError(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None


class _FailureView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None
    page_no: int | None = None


class _DomainError(Exception):
    """Structured domain error carrying contract error code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = (
            ERROR_HTTP_STATUS.get(code, 500) if http_status is None else http_status
        )
        self.retryable = retryable
        self.details = details

    def to_api_error(self) -> _ApiError:
        return ApiError(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            details=self.details,
        )


ApiError = resolve_contract_symbol("errors", "ApiError", _ApiError)
FailureView = resolve_contract_symbol("errors", "FailureView", _FailureView)
DomainError = resolve_contract_symbol("errors", "DomainError", _DomainError)
