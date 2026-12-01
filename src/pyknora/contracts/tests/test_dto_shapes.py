"""DTO 必填/可选/字段形状 —— 契约回归闸门。

锁定 B 域 DTO 的字段名与类型稳定，C/A/D 按此对接时不因字段改名/类型漂移返工。
"""

from __future__ import annotations

from dataclasses import fields

from pyknora.contracts.common import (
    ActiveScope,
    AttemptRef,
    JobPayloadV1,
    SourceLocator,
    SourceRef,
    VersionRef,
)
from pyknora.contracts.enums import JobType
from pyknora.contracts.knowledge import (
    DocumentChunk,
    DocumentVersion,
    KbInput,
    KbView,
    SourceArchiveView,
)


def _names(cls: type) -> set[str]:
    return {f.name for f in fields(cls)}


def test_version_ref_fields() -> None:
    assert _names(VersionRef) == {"workspace_id", "kb_id", "document_id", "version_id"}


def test_source_ref_fields() -> None:
    assert _names(SourceRef) == {
        "workspace_id",
        "kb_id",
        "document_id",
        "version_id",
        "chunk_id",
    }


def test_source_locator_default_kind() -> None:
    loc = SourceLocator(kind="TEXT_LINES", line_start=1, line_end=4)
    assert loc.kind == "TEXT_LINES"
    assert loc.line_start == 1
    assert loc.line_end == 4


def test_job_payload_v1_schema_version() -> None:
    payload = JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id="w",
        job_id="j",
        request_id="r",
        actor_id="a",
        target_id="t",
        kb_id="k",
        document_id="d",
        version_id="v",
    )
    assert payload.schema_version == 1
    assert payload.job_type is JobType.INGEST_FILE


def test_attempt_ref_fields() -> None:
    assert _names(AttemptRef) == {
        "workspace_id",
        "job_id",
        "attempt_id",
        "attempt_no",
        "target_id",
    }


def test_active_scope_fields() -> None:
    assert _names(ActiveScope) == {"workspace_id", "kb_ids", "active_version_ids"}


def test_kb_input_fields() -> None:
    assert _names(KbInput) == {"name", "description"}


def test_kb_view_fields() -> None:
    assert _names(KbView) == {
        "workspace_id",
        "kb_id",
        "name",
        "description",
        "created_at",
        "updated_at",
    }


def test_document_version_fields() -> None:
    assert _names(DocumentVersion) == {
        "workspace_id",
        "kb_id",
        "document_id",
        "version_id",
        "version_no",
        "status",
        "source_type",
        "sha256",
        "created_at",
        "published_at",
        "failure",
    }


def test_source_archive_view_fields() -> None:
    assert _names(SourceArchiveView) == {
        "workspace_id",
        "kb_id",
        "document_id",
        "version_id",
        "source_archive_id",
        "storage_key",
        "filename",
        "media_type",
        "size_bytes",
        "sha256",
    }


def test_document_chunk_fields() -> None:
    assert _names(DocumentChunk) == {
        "workspace_id",
        "kb_id",
        "document_id",
        "version_id",
        "chunk_id",
        "chunk_ordinal",
        "text",
        "locator",
        "attempt_id",
    }
