"""枚举值与兼容性 —— 契约回归闸门。

锁定 B 域枚举取值与 02 规范一致；任何人改动枚举都会触发失败，
守住「阶段 0 冻结后只做向后兼容新增」的约定。
"""

from __future__ import annotations

from pyknora.contracts.enums import (
    BatchOutcome,
    JobStatus,
    JobType,
    SourceType,
    VersionStatus,
)


def test_source_type_values() -> None:
    assert {m.value for m in SourceType} == {"FILE", "URL"}


def test_version_status_values() -> None:
    assert {m.value for m in VersionStatus} == {"QUEUED", "PARSING", "READY", "FAILED"}


def test_job_status_values() -> None:
    assert {m.value for m in JobStatus} == {
        "QUEUED",
        "RUNNING",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
    }


def test_job_type_values() -> None:
    # 本期不含 FETCH_URL（URL 抓取不在精简范围）
    assert {m.value for m in JobType} == {
        "INGEST_FILE",
        "CLEANUP_VERSION",
        "CLEANUP_DOCUMENT",
        "CLEANUP_KB",
        "CLEANUP_WORKSPACE",
    }


def test_batch_outcome_values() -> None:
    assert {m.value for m in BatchOutcome} == {"ACCEPTED", "SKIPPED", "REJECTED"}


def test_enums_are_string_compatible() -> None:
    # 转 Pydantic 前，枚举值需能稳定序列化为大写字符串
    assert SourceType.FILE == "FILE"
    assert VersionStatus.READY.value == "READY"
