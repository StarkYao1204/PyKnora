"""第一阶段（M0）契约增量回归：新增 DTO 形状、枚举值与端口方法声明。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from pyknora.contracts.enums import GenerationStatus, JobType, VersionVerdict
from pyknora.contracts.ingestion import (
    Chunker,
    ChunkPolicy,
    DocumentParser,
    ParsedContent,
    TextChunk,
)
from pyknora.contracts.knowledge import (
    ActiveScope,
    AttemptRef,
    ContentReader,
    HighlightRange,
    JobPayloadV1,
    PublishPort,
    VersionDecision,
    VersionJudgePort,
)
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    GenerationPort,
    GenerationView,
    IndexWritePort,
    MigrationLogEntry,
    RetrievalPort,
    ValidationReport,
)

_SHA = "a" * 64


def _ids() -> dict[str, uuid.UUID]:
    return {key: uuid.uuid4() for key in ("workspace_id", "kb_id", "document_id", "version_id")}


def test_generation_status_values() -> None:
    assert [item.value for item in GenerationStatus] == ["BUILDING", "ACTIVE", "FAILED", "RETIRED"]


def test_version_verdict_values() -> None:
    assert [item.value for item in VersionVerdict] == ["NEW", "UNCHANGED", "CHANGED"]


def test_job_payload_v1_ingest_file_roundtrip() -> None:
    ids = _ids()
    payload = JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        actor_id=uuid.uuid4(),
        actor_type="USER",
        expected_attempt_no=1,
        target_id=ids["version_id"],
        request_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        **ids,
    )
    restored = JobPayloadV1.model_validate_json(payload.model_dump_json())
    assert restored == payload
    assert restored.schema_version == 1


def test_job_payload_v1_rejects_missing_ingest_ids() -> None:
    with pytest.raises(ValidationError):
        JobPayloadV1(
            job_type=JobType.INGEST_FILE,
            workspace_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            request_id=uuid.uuid4(),
            actor_id=uuid.uuid4(),
            actor_type="USER",
            expected_attempt_no=1,
            target_id=uuid.uuid4(),
        )


def test_job_payload_v1_rejects_unknown_fields() -> None:
    ids = _ids()
    with pytest.raises(ValidationError):
        JobPayloadV1.model_validate(
            {
                "job_type": "INGEST_FILE",
                "actor_id": str(uuid.uuid4()),
                "actor_type": "USER",
                "expected_attempt_no": 1,
                "target_id": str(ids["version_id"]),
                "request_id": str(uuid.uuid4()),
                "job_id": str(uuid.uuid4()),
                "surprise": True,
                **{k: str(v) for k, v in ids.items()},
            }
        )


def test_attempt_ref_requires_positive_attempt_no() -> None:
    with pytest.raises(ValidationError):
        AttemptRef(
            workspace_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            attempt_id=uuid.uuid4(),
            attempt_no=0,
            target_id=uuid.uuid4(),
        )


def test_version_decision_requires_sha256() -> None:
    with pytest.raises(ValidationError):
        VersionDecision(verdict=VersionVerdict.NEW, content_sha256="xyz")
    decision = VersionDecision(verdict=VersionVerdict.UNCHANGED, content_sha256=_SHA)
    assert decision.document_id is None


def test_active_scope_defaults_empty_versions() -> None:
    from pyknora.contracts.enums import GrantLevel
    from pyknora.contracts.identity import AuthContext, AuthorizedScope

    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type="USER",
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )
    scope = AuthorizedScope(context=ctx, kb_ids=[uuid.uuid4()], action=GrantLevel.READ)
    active = ActiveScope(scope=scope)
    assert active.active_version_ids == frozenset()


def test_highlight_range_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        HighlightRange(start=5, end=2)


def test_config_fingerprint_requires_sha256() -> None:
    with pytest.raises(ValidationError):
        ConfigFingerprint(
            chunk_size=500,
            chunk_overlap=50,
            embedding_config_id=uuid.uuid4(),
            preprocessing_version="v1",
            fingerprint_sha256="nope",
        )


def test_chunk_policy_rejects_overlap_ge_size() -> None:
    with pytest.raises(ValidationError):
        ChunkPolicy(chunk_size=100, chunk_overlap=100, strategy="LINES")


def test_text_chunk_rejects_inverted_lines() -> None:
    with pytest.raises(ValidationError):
        TextChunk(chunk_no=0, text="x", line_start=9, line_end=2)


def test_parsed_content_shape() -> None:
    from pyknora.contracts.enums import SourceType

    parsed = ParsedContent(text="hello", source_type=SourceType.FILE, line_count=1)
    assert parsed.line_count == 1


def test_generation_view_and_migration_log_shape() -> None:
    now = datetime.now(UTC)
    fp = ConfigFingerprint(
        chunk_size=500,
        chunk_overlap=50,
        embedding_config_id=uuid.uuid4(),
        preprocessing_version="v1",
        fingerprint_sha256=_SHA,
    )
    view = GenerationView(
        generation_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        config_fingerprint=fp,
        status=GenerationStatus.BUILDING,
        created_at=now,
    )
    assert view.activated_at is None
    report = ValidationReport(
        count_ok=True,
        isolation_ok=True,
        reference_integrity_ok=True,
        sample_search_ok=True,
        passed=True,
    )
    log = MigrationLogEntry(
        migration_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        from_generation_id=uuid.uuid4(),
        to_generation_id=view.generation_id,
        from_fingerprint=fp,
        to_fingerprint=fp,
        started_at=now,
        finished_at=now,
        processed_documents=3,
        validation=report,
        operator_id=uuid.uuid4(),
    )
    assert log.rollback_reason is None


def test_stage01_ports_declare_contract_methods() -> None:
    expectations = {
        VersionJudgePort: ("judge_version",),
        PublishPort: ("activate_version",),
        ContentReader: ("active_scope", "get_excerpt"),
        IndexWritePort: ("upsert_pending", "delete_version"),
        RetrievalPort: ("hybrid_search",),
        GenerationPort: ("start_build", "validate", "activate", "rollback"),
        DocumentParser: ("parse",),
        Chunker: ("chunk",),
    }
    for port, methods in expectations.items():
        for name in methods:
            assert callable(getattr(port, name)), f"{port.__name__}.{name} missing"
