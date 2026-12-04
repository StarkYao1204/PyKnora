"""枚举值与契约一致。"""

from __future__ import annotations

from pyknora.contracts.enums import (
    GrantLevel,
    ModelType,
    Role,
    RunStatus,
    UserStatus,
    VersionStatus,
)


def test_role_values() -> None:
    assert [item.value for item in Role] == ["WORKSPACE_ADMIN", "USER"]


def test_user_status_values() -> None:
    assert [item.value for item in UserStatus] == ["PENDING", "ACTIVE", "REJECTED"]


def test_grant_level_order() -> None:
    assert GrantLevel.READ.value == "READ"
    assert GrantLevel.WRITE.value == "WRITE"
    assert GrantLevel.MANAGE.value == "MANAGE"


def test_model_type_values() -> None:
    assert [item.value for item in ModelType] == ["CHAT", "EMBEDDING", "RERANK", "VISION"]


def test_run_terminal_statuses() -> None:
    assert set(RunStatus) == {
        RunStatus.RUNNING,
        RunStatus.COMPLETED,
        RunStatus.CANCELLED,
        RunStatus.FAILED,
        RunStatus.TIMEOUT,
    }


def test_version_status_values() -> None:
    assert [item.value for item in VersionStatus] == [
        "QUEUED",
        "PARSING",
        "READY",
        "FAILED",
    ]
