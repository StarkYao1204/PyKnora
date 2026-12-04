"""错误码、ApiError、FailureView、DomainError。"""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    INVALID_CURSOR = "INVALID_CURSOR"
    URL_INVALID = "URL_INVALID"
    SESSION_REQUIRED = "SESSION_REQUIRED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    FORBIDDEN = "FORBIDDEN"
    CSRF_INVALID = "CSRF_INVALID"
    URL_POLICY_BLOCKED = "URL_POLICY_BLOCKED"
    NOT_FOUND = "NOT_FOUND"
    VERSION_UNAVAILABLE = "VERSION_UNAVAILABLE"
    KB_NAME_CONFLICT = "KB_NAME_CONFLICT"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_STALE = "CONFIRMATION_STALE"
    INVALID_STATE = "INVALID_STATE"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    STREAM_ALREADY_EXISTS = "STREAM_ALREADY_EXISTS"
    MODEL_PROBE_REQUIRED = "MODEL_PROBE_REQUIRED"
    MODEL_MIGRATION_REQUIRED = "MODEL_MIGRATION_REQUIRED"
    DOC_TITLE_CONFLICT = "DOC_TITLE_CONFLICT"
    VERSION_DUPLICATE = "VERSION_DUPLICATE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_BAD_RESPONSE = "UPSTREAM_BAD_RESPONSE"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    REVIEW_REJECTED = "REVIEW_REJECTED"
    QUEUE_UNAVAILABLE = "QUEUE_UNAVAILABLE"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    ACCOUNT_PENDING = "ACCOUNT_PENDING"
    ACCOUNT_REJECTED = "ACCOUNT_REJECTED"
    ACCOUNT_DISABLED = "ACCOUNT_DISABLED"
    USERNAME_TAKEN = "USERNAME_TAKEN"
    ADMIN_CODE_INVALID = "ADMIN_CODE_INVALID"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.INVALID_CURSOR: 400,
    ErrorCode.URL_INVALID: 400,
    ErrorCode.SESSION_REQUIRED: 401,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.CSRF_INVALID: 403,
    ErrorCode.URL_POLICY_BLOCKED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.VERSION_UNAVAILABLE: 410,
    ErrorCode.KB_NAME_CONFLICT: 409,
    ErrorCode.CONFIRMATION_REQUIRED: 409,
    ErrorCode.CONFIRMATION_STALE: 409,
    ErrorCode.INVALID_STATE: 409,
    ErrorCode.IDEMPOTENCY_CONFLICT: 409,
    ErrorCode.STREAM_ALREADY_EXISTS: 409,
    ErrorCode.MODEL_PROBE_REQUIRED: 409,
    ErrorCode.MODEL_MIGRATION_REQUIRED: 409,
    ErrorCode.DOC_TITLE_CONFLICT: 409,
    ErrorCode.VERSION_DUPLICATE: 409,
    ErrorCode.FILE_TOO_LARGE: 413,
    ErrorCode.UNSUPPORTED_FILE_TYPE: 415,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.UPSTREAM_BAD_RESPONSE: 502,
    ErrorCode.UPSTREAM_UNAVAILABLE: 503,
    ErrorCode.UPSTREAM_TIMEOUT: 504,
    ErrorCode.QUEUE_UNAVAILABLE: 503,
    ErrorCode.NOT_IMPLEMENTED: 501,
    ErrorCode.ACCOUNT_PENDING: 403,
    ErrorCode.ACCOUNT_REJECTED: 403,
    ErrorCode.ACCOUNT_DISABLED: 403,
    ErrorCode.USERNAME_TAKEN: 409,
    ErrorCode.ADMIN_CODE_INVALID: 403,
}

# 这些错误码只出现在任务的 failure 中，任务详情接口仍返回 200；不得映射为 HTTP 错误。
TASK_ONLY_ERROR_CODES: frozenset[str] = frozenset({"REVIEW_REJECTED"})

# details 只允许 01 §1.1 / 02 §2.1 约定的公开字段；未列出的错误码一律不带 details。
ERROR_DETAILS_WHITELIST: dict[str, frozenset[str]] = {
    "CONFIRMATION_REQUIRED": frozenset({"confirmation_token", "expires_at"}),
    "CONFIRMATION_STALE": frozenset({"confirmation_token", "expires_at"}),
    "STREAM_ALREADY_EXISTS": frozenset({"run_id"}),
    "RATE_LIMITED": frozenset({"retry_after_ms"}),
    "URL_POLICY_BLOCKED": frozenset({"reason_code"}),
    "REVIEW_REJECTED": frozenset({"page_no"}),
}


def filter_error_details(code: str, details: dict[str, Any] | None) -> dict[str, Any] | None:
    """按错误码白名单裁剪 details，防止内部字段泄露到响应。"""
    if not details:
        return None
    allowed = ERROR_DETAILS_WHITELIST.get(code, frozenset())
    filtered = {key: value for key, value in details.items() if key in allowed}
    return filtered or None


class ApiError(BaseModel):
    code: str
    message: str
    retryable: bool
    details: dict[str, Any] | None = None


class FailureView(BaseModel):
    code: str
    message: str
    retryable: bool
    details: dict[str, Any] | None = None
    page_no: int | None = None


class FieldError(BaseModel):
    field: str
    message: str


class ErrorEnvelope(BaseModel):
    error: ApiError
    request_id: uuid.UUID
    field_errors: list[FieldError] | None = Field(default=None)


class DomainError(Exception):
    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
        status: int | None = None,
    ) -> None:
        self.code = code.value if isinstance(code, ErrorCode) else code
        if self.code in TASK_ONLY_ERROR_CODES:
            raise ValueError(f"{self.code} 只用于任务 failure，不能作为 HTTP 错误")
        self.message = message
        self.retryable = retryable
        self.details = filter_error_details(self.code, details)
        if status is not None:
            self.status = status
        else:
            try:
                self.status = ERROR_HTTP_STATUS.get(ErrorCode(self.code), 400)
            except ValueError:
                self.status = 400
        super().__init__(message)

    def to_api_error(self) -> ApiError:
        return ApiError(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            details=self.details,
        )
