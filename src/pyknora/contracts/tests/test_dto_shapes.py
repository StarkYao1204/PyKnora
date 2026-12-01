"""DTO 的形状、类型约束与敏感字段脱敏。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from pyknora.contracts.common import ApiResponse, Page, SessionView, UserView
from pyknora.contracts.enums import ModelType
from pyknora.contracts.errors import ApiError, DomainError, ErrorEnvelope, FailureView
from pyknora.contracts.model_config import ModelRuntime


def test_api_response_shape() -> None:
    rid = uuid.uuid4()
    response = ApiResponse[dict](data={"ok": True}, request_id=rid)
    assert response.model_dump(mode="json") == {
        "data": {"ok": True},
        "request_id": str(rid),
    }


def test_api_response_rejects_non_uuid_request_id() -> None:
    with pytest.raises(ValidationError):
        ApiResponse[dict](data={}, request_id="rid-1")


def test_page_defaults() -> None:
    page = Page[str]()
    assert page.items == []
    assert page.next_cursor is None


def test_api_error_requires_code_and_message() -> None:
    with pytest.raises(ValidationError):
        ApiError(code="X")


def test_failure_view_allows_page_no() -> None:
    failure = FailureView(
        code="REVIEW_REJECTED", message="低质", retryable=False, page_no=7
    )
    assert failure.page_no == 7


def test_model_runtime_never_exposes_api_key() -> None:
    runtime = ModelRuntime(
        workspace_id=uuid.uuid4(),
        model_config_id=uuid.uuid4(),
        model_type=ModelType.CHAT,
        config_version=1,
        provider="deepseek",
        endpoint="https://example.com/v1",
        model_name="chat",
        api_key="sk-secret-123",
        timeout_ms=60_000,
    )
    assert "sk-secret-123" not in repr(runtime)
    assert "sk-secret-123" not in str(runtime.model_dump(mode="json"))


def test_error_envelope_rejects_non_uuid_request_id() -> None:
    with pytest.raises(ValidationError):
        ErrorEnvelope(
            error=ApiError(code="X", message="x", retryable=False), request_id="rid-1"
        )


def test_error_details_whitelist_drops_unlisted_fields() -> None:
    exc = DomainError(
        "CONFIRMATION_REQUIRED",
        "需要确认",
        details={
            "confirmation_token": "tok",
            "expires_at": "t",
            "internal_secret": "漏",
        },
    )
    assert exc.details == {"confirmation_token": "tok", "expires_at": "t"}


def test_error_details_without_whitelist_are_dropped() -> None:
    exc = DomainError("FORBIDDEN", "拒绝", details={"sql": "select *"})
    assert exc.details is None


def test_time_serializes_as_utc_rfc3339() -> None:
    user = UserView(user_id=uuid.uuid4(), username="alice", display_name="Alice")
    session = SessionView(
        user=user,
        expires_at=datetime(2026, 11, 30, 8, 30, 0, 123456),
        csrf_token="csrf",
    )
    assert session.model_dump(mode="json")["expires_at"] == "2026-11-30T08:30:00.123Z"
    assert session.expires_at.tzinfo == UTC


def test_time_converts_aware_datetime_to_utc() -> None:
    user = UserView(user_id=uuid.uuid4(), username="alice", display_name="Alice")
    aware = datetime(2026, 11, 30, 16, 30, tzinfo=timezone(timedelta(hours=8)))
    session = SessionView(user=user, expires_at=aware, csrf_token="csrf")
    assert session.model_dump(mode="json")["expires_at"] == "2026-11-30T08:30:00.000Z"
