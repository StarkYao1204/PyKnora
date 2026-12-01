"""Contract DTO mirrors for streamlined scope (aligned with 02-统一数据与字段规范.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from pyknora.devtools.compat.enums import (
    AuditOutcome,
    GrantLevel,
    JobType,
    ModelConfigStatus,
    ModelType,
    Role,
    RunKind,
    RunStatus,
)
from pyknora.devtools.compat.errors import FailureView
from pyknora.devtools.compat.loader import resolve_contract_symbol


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _AuthPrincipal(_StrictModel):
    user_id: UUID
    auth_session_id: UUID


class _AuthContext(_StrictModel):
    request_id: UUID
    actor_type: Literal["USER", "SERVICE"]
    actor_id: UUID
    workspace_id: UUID
    role: Role | None = None
    auth_session_id: UUID | None = None


class _AuthorizedScope(_StrictModel):
    context: _AuthContext
    kb_ids: tuple[UUID, ...]
    action: GrantLevel

    @model_validator(mode="after")
    def _validate_kb_ids(self) -> _AuthorizedScope:
        if not self.kb_ids:
            raise ValueError("kb_ids must not be empty.")
        return self


class _KbGrantView(_StrictModel):
    workspace_id: UUID
    kb_id: UUID
    user_id: UUID
    level: GrantLevel


class _ProbeResult(_StrictModel):
    ok: bool
    latency_ms: int = Field(ge=0)
    checked_at: datetime
    embedding_dimension: int | None = Field(default=None, ge=1)
    failure: FailureView | None = None


class _ModelConfigView(_StrictModel):
    model_config_id: UUID
    workspace_id: UUID
    model_type: ModelType
    config_version: int = Field(ge=1)
    provider: str
    endpoint: str
    model_name: str
    api_key_masked: str
    timeout_ms: int = Field(ge=1)
    status: ModelConfigStatus
    last_probe: _ProbeResult | None = None


class _ModelRuntime(_StrictModel):
    workspace_id: UUID
    model_config_id: UUID
    model_type: ModelType
    config_version: int = Field(ge=1)
    provider: str
    endpoint: str
    model_name: str
    api_key: SecretStr
    timeout_ms: int = Field(ge=1)
    embedding_dimension: int | None = Field(default=None, ge=1)


class _EmbeddingMigrationPlan(_StrictModel):
    plan_id: UUID
    workspace_id: UUID
    from_config_id: UUID
    to_config_id: UUID
    active_version_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: datetime


class _ExecutionBudget(_StrictModel):
    deadline_at: datetime
    remaining_steps: int = Field(ge=0)
    remaining_tokens: int = Field(ge=0)
    remaining_calls: int = Field(ge=0)


class _AttemptRef(_StrictModel):
    workspace_id: UUID
    job_id: UUID
    attempt_id: UUID
    attempt_no: int = Field(ge=1)
    target_id: UUID


class _ExecutionContext(_StrictModel):
    auth: _AuthContext
    run_id: UUID
    budget: _ExecutionBudget
    attempt: _AttemptRef | None = None


class _RunStartSpec(_StrictModel):
    context: _AuthContext
    kind: RunKind
    target_id: UUID | None = None
    session_id: UUID | None = None


class _RunOutcome(_StrictModel):
    status: RunStatus
    failure: FailureView | None = None

    @model_validator(mode="after")
    def _must_be_terminal(self) -> _RunOutcome:
        if self.status == RunStatus.RUNNING:
            raise ValueError("RunOutcome status must be a terminal RunStatus.")
        return self


class _RunView(_StrictModel):
    run_id: UUID
    request_id: UUID
    workspace_id: UUID
    kind: RunKind
    status: RunStatus
    target_id: UUID | None = None
    session_id: UUID | None = None
    started_at: datetime
    finished_at: datetime | None = None
    failure: FailureView | None = None


class _AuditEventInput(_StrictModel):
    context: _AuthContext
    action: str
    outcome: AuditOutcome
    target_type: str
    target_id: UUID | None = None
    run_id: UUID | None = None
    reason_code: str | None = None


class _AuditEventView(_StrictModel):
    audit_id: UUID
    workspace_id: UUID
    actor_id: UUID
    request_id: UUID
    action: str
    outcome: AuditOutcome
    target_type: str
    target_id: UUID | None = None
    run_id: UUID | None = None
    reason_code: str | None = None
    created_at: datetime


class _VersionRef(_StrictModel):
    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID


class _SourceRef(_StrictModel):
    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_id: UUID


class _SourceLocator(_StrictModel):
    kind: Literal["PDF_PAGE", "SECTION", "TEXT_LINES", "WEB_SECTION"]
    page_no: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    bbox: list[float] | None = None
    section_path: list[str] | None = None
    anchor: str | None = None
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    source_url: str | None = None

    @model_validator(mode="after")
    def _validate_by_kind(self) -> _SourceLocator:
        if self.kind == "PDF_PAGE" and self.page_no is None:
            raise ValueError("PDF_PAGE locator requires page_no.")
        if self.kind == "SECTION" and not self.section_path:
            raise ValueError("SECTION locator requires non-empty section_path.")
        if self.kind == "TEXT_LINES" and (
            self.line_start is None or self.line_end is None
        ):
            raise ValueError("TEXT_LINES locator requires line_start and line_end.")
        if self.kind == "WEB_SECTION" and (
            not self.source_url or not self.section_path
        ):
            raise ValueError(
                "WEB_SECTION locator requires source_url and section_path."
            )
        return self


class _HighlightRange(_StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> _HighlightRange:
        if self.end < self.start:
            raise ValueError("end must be >= start.")
        return self


class _SourceExcerpt(_StrictModel):
    ref: _SourceRef
    title: str
    locator: _SourceLocator
    text: str
    highlight_ranges: list[_HighlightRange] = Field(default_factory=list)


class _ActiveScope(_StrictModel):
    scope: _AuthorizedScope
    active_version_ids: frozenset[UUID] = Field(default_factory=frozenset)


class _EmbeddingBatch(_StrictModel):
    model_config_id: UUID
    dimension: int = Field(ge=1)
    vectors: list[list[float]]

    @model_validator(mode="after")
    def _validate_dimensions(self) -> _EmbeddingBatch:
        for idx, vec in enumerate(self.vectors):
            if len(vec) != self.dimension:
                raise ValueError(
                    f"Vector at index {idx} has len={len(vec)}, expected dimension={self.dimension}"
                )
        return self


class _SearchEntry(_StrictModel):
    ref: _SourceRef
    embedding_config_id: UUID
    dimension: int = Field(ge=1)
    embedding: list[float]
    keyword_tokens: list[str]

    @model_validator(mode="after")
    def _validate_embedding_len(self) -> _SearchEntry:
        if len(self.embedding) != self.dimension:
            raise ValueError(
                f"SearchEntry embedding length {len(self.embedding)} != dimension {self.dimension}"
            )
        return self


class _Evidence(_StrictModel):
    ref: _SourceRef
    text: str
    locator: _SourceLocator
    title: str
    score: float
    rank: int = Field(ge=1)


class _JobPayloadV1(_StrictModel):
    schema_version: Literal[1] = 1
    job_type: JobType
    workspace_id: UUID
    job_id: UUID
    request_id: UUID
    actor_id: UUID
    actor_type: Literal["USER", "SERVICE"]
    expected_attempt_no: int = Field(ge=1)
    target_id: UUID
    kb_id: UUID | None = None
    document_id: UUID | None = None
    version_id: UUID | None = None
    url_import_id: UUID | None = None

    @model_validator(mode="after")
    def _validate_job_type_fields(self) -> _JobPayloadV1:
        if self.job_type == JobType.INGEST_FILE:
            if not (self.kb_id and self.document_id and self.version_id):
                raise ValueError(
                    "INGEST_FILE requires kb_id, document_id, and version_id."
                )
        elif self.job_type == JobType.FETCH_URL:
            if not (self.kb_id and self.url_import_id):
                raise ValueError("FETCH_URL requires kb_id and url_import_id.")
        elif self.job_type == JobType.CLEANUP_VERSION:
            if not (self.kb_id and self.document_id and self.version_id):
                raise ValueError(
                    "CLEANUP_VERSION requires kb_id, document_id, and version_id."
                )
        elif self.job_type == JobType.CLEANUP_DOCUMENT:
            if not (self.kb_id and self.document_id):
                raise ValueError("CLEANUP_DOCUMENT requires kb_id and document_id.")
        elif self.job_type == JobType.CLEANUP_KB and not self.kb_id:
            raise ValueError("CLEANUP_KB requires kb_id.")
        return self


class _ApiResponseEnvelope(_StrictModel):
    data: Any
    request_id: UUID


AuthPrincipal = resolve_contract_symbol("auth", "AuthPrincipal", _AuthPrincipal)
AuthContext = resolve_contract_symbol("auth", "AuthContext", _AuthContext)
AuthorizedScope = resolve_contract_symbol("auth", "AuthorizedScope", _AuthorizedScope)
KbGrantView = resolve_contract_symbol("auth", "KbGrantView", _KbGrantView)

ProbeResult = resolve_contract_symbol("model_config", "ProbeResult", _ProbeResult)
ModelConfigView = resolve_contract_symbol(
    "model_config", "ModelConfigView", _ModelConfigView
)
ModelRuntime = resolve_contract_symbol("model_config", "ModelRuntime", _ModelRuntime)
EmbeddingMigrationPlan = resolve_contract_symbol(
    "model_config", "EmbeddingMigrationPlan", _EmbeddingMigrationPlan
)

ExecutionBudget = resolve_contract_symbol(
    "runtime", "ExecutionBudget", _ExecutionBudget
)
ExecutionContext = resolve_contract_symbol(
    "runtime", "ExecutionContext", _ExecutionContext
)
RunStartSpec = resolve_contract_symbol("runtime", "RunStartSpec", _RunStartSpec)
RunOutcome = resolve_contract_symbol("runtime", "RunOutcome", _RunOutcome)
RunView = resolve_contract_symbol("runtime", "RunView", _RunView)
AuditEventInput = resolve_contract_symbol(
    "runtime", "AuditEventInput", _AuditEventInput
)
AuditEventView = resolve_contract_symbol("runtime", "AuditEventView", _AuditEventView)

VersionRef = resolve_contract_symbol("knowledge", "VersionRef", _VersionRef)
SourceRef = resolve_contract_symbol("knowledge", "SourceRef", _SourceRef)
SourceLocator = resolve_contract_symbol("knowledge", "SourceLocator", _SourceLocator)
HighlightRange = resolve_contract_symbol("knowledge", "HighlightRange", _HighlightRange)
SourceExcerpt = resolve_contract_symbol("knowledge", "SourceExcerpt", _SourceExcerpt)
AttemptRef = resolve_contract_symbol("knowledge", "AttemptRef", _AttemptRef)
ActiveScope = resolve_contract_symbol("knowledge", "ActiveScope", _ActiveScope)
JobPayloadV1 = resolve_contract_symbol("knowledge", "JobPayloadV1", _JobPayloadV1)

EmbeddingBatch = resolve_contract_symbol("qa", "EmbeddingBatch", _EmbeddingBatch)
SearchEntry = resolve_contract_symbol("qa", "SearchEntry", _SearchEntry)
Evidence = resolve_contract_symbol("qa", "Evidence", _Evidence)

ApiResponseEnvelope = resolve_contract_symbol(
    "common", "ApiResponse", _ApiResponseEnvelope
)
