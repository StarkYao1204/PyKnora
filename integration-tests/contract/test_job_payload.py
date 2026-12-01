"""P0 contract regression tests for JobPayloadV1 and frozen core enumerations."""

from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from pyknora.devtools.compat.dtos import JobPayloadV1
from pyknora.devtools.compat.enums import (
    GrantLevel,
    JobStatus,
    JobType,
    ModelConfigStatus,
    ModelType,
    Role,
    RunStatus,
    VersionStatus,
)


def test_job_payload_v1_valid_ingest_file_roundtrip() -> None:
    payload = JobPayloadV1(
        schema_version=1,
        job_type=JobType.INGEST_FILE,
        workspace_id=UUID("10000000-0000-4000-8000-000000000001"),
        kb_id=UUID("10000000-0000-4000-8000-000000000020"),
        document_id=UUID("10000000-0000-4000-8000-000000000040"),
        version_id=UUID("10000000-0000-4000-8000-000000000041"),
        job_id=UUID("10000000-0000-4000-8000-000000000042"),
        target_id=UUID("10000000-0000-4000-8000-000000000041"),
        request_id=UUID("10000000-0000-4000-8000-000000000043"),
        actor_id=UUID("10000000-0000-4000-8000-000000000002"),
        actor_type="USER",
        expected_attempt_no=1,
    )
    restored = JobPayloadV1.model_validate_json(payload.model_dump_json())
    assert restored == payload


def test_job_payload_v1_rejects_missing_ingest_ids() -> None:
    with pytest.raises(ValidationError):
        JobPayloadV1(
            schema_version=1,
            job_type=JobType.INGEST_FILE,
            workspace_id=UUID("10000000-0000-4000-8000-000000000001"),
            job_id=UUID("10000000-0000-4000-8000-000000000042"),
            target_id=UUID("10000000-0000-4000-8000-000000000041"),
            request_id=UUID("10000000-0000-4000-8000-000000000043"),
            actor_id=UUID("10000000-0000-4000-8000-000000000002"),
            actor_type="USER",
            expected_attempt_no=1,
        )


def test_job_payload_v1_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        JobPayloadV1.model_validate(
            {
                "schema_version": 1,
                "job_type": "CLEANUP_KB",
                "workspace_id": "10000000-0000-4000-8000-000000000001",
                "kb_id": "10000000-0000-4000-8000-000000000020",
                "job_id": "10000000-0000-4000-8000-000000000042",
                "target_id": "10000000-0000-4000-8000-000000000020",
                "request_id": "10000000-0000-4000-8000-000000000043",
                "actor_id": "10000000-0000-4000-8000-000000000002",
                "actor_type": "USER",
                "expected_attempt_no": 1,
                "raw_secret_blob": "forbidden",
            }
        )


def test_frozen_core_enums_match_contract_spec() -> None:
    assert {r.value for r in Role} == {
        "WORKSPACE_ADMIN",
        "CONTRIBUTOR",
        "KNOWLEDGE_USER",
    }
    assert {g.value for g in GrantLevel} == {"READ", "WRITE", "MANAGE"}
    assert {m.value for m in ModelType} == {"CHAT", "EMBEDDING", "RERANK"}
    assert {s.value for s in ModelConfigStatus} == {"DRAFT", "ACTIVE", "RETIRED"}
    assert {v.value for v in VersionStatus} == {"QUEUED", "PARSING", "READY", "FAILED"}
    assert {j.value for j in JobStatus} == {
        "QUEUED",
        "RUNNING",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
    }
    assert {r.value for r in RunStatus} == {
        "RUNNING",
        "COMPLETED",
        "CANCELLED",
        "FAILED",
        "TIMEOUT",
    }
