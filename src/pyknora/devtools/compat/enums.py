"""Contract enum mirrors (early reference set; real contracts win once adopted)."""

from __future__ import annotations

from enum import StrEnum

from pyknora.devtools.compat.loader import resolve_contract_symbol


class _Role(StrEnum):
    WORKSPACE_ADMIN = "WORKSPACE_ADMIN"
    CONTRIBUTOR = "CONTRIBUTOR"
    KNOWLEDGE_USER = "KNOWLEDGE_USER"


class _GrantLevel(StrEnum):
    READ = "READ"
    WRITE = "WRITE"
    MANAGE = "MANAGE"


class _ModelType(StrEnum):
    CHAT = "CHAT"
    EMBEDDING = "EMBEDDING"
    RERANK = "RERANK"


class _ModelConfigStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"


class _RunKind(StrEnum):
    CHAT = "CHAT"
    INGEST = "INGEST"
    URL_IMPORT = "URL_IMPORT"
    CLEANUP = "CLEANUP"
    MODEL_PROBE = "MODEL_PROBE"
    MODEL_CONFIG = "MODEL_CONFIG"
    MIGRATION = "MIGRATION"


class _RunStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"


class _SourceType(StrEnum):
    FILE = "FILE"
    URL = "URL"


class _RecognitionSource(StrEnum):
    NATIVE = "NATIVE"
    OCR = "OCR"
    VISION = "VISION"


class _VersionStatus(StrEnum):
    QUEUED = "QUEUED"
    PARSING = "PARSING"
    READY = "READY"
    FAILED = "FAILED"


class _JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class _IngestStage(StrEnum):
    QUEUED = "QUEUED"
    FETCH = "FETCH"
    PARSE = "PARSE"
    OCR = "OCR"
    OCR_REVIEW = "OCR_REVIEW"
    VISION = "VISION"
    VISION_REVIEW = "VISION_REVIEW"
    CHUNK = "CHUNK"
    EMBED = "EMBED"
    INDEX = "INDEX"
    PUBLISH = "PUBLISH"
    CLEANUP = "CLEANUP"
    DONE = "DONE"


class _BatchOutcome(StrEnum):
    ACCEPTED = "ACCEPTED"
    SKIPPED = "SKIPPED"
    REJECTED = "REJECTED"


class _JobType(StrEnum):
    INGEST_FILE = "INGEST_FILE"
    FETCH_URL = "FETCH_URL"
    CLEANUP_VERSION = "CLEANUP_VERSION"
    CLEANUP_DOCUMENT = "CLEANUP_DOCUMENT"
    CLEANUP_KB = "CLEANUP_KB"
    CLEANUP_WORKSPACE = "CLEANUP_WORKSPACE"


class _AuditOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    DENIED = "DENIED"
    ERROR = "ERROR"


Role = resolve_contract_symbol("enums", "Role", _Role)
GrantLevel = resolve_contract_symbol("enums", "GrantLevel", _GrantLevel)
ModelType = resolve_contract_symbol("enums", "ModelType", _ModelType)
ModelConfigStatus = resolve_contract_symbol("enums", "ModelConfigStatus", _ModelConfigStatus)
RunKind = resolve_contract_symbol("enums", "RunKind", _RunKind)
RunStatus = resolve_contract_symbol("enums", "RunStatus", _RunStatus)
SourceType = resolve_contract_symbol("enums", "SourceType", _SourceType)
RecognitionSource = resolve_contract_symbol("enums", "RecognitionSource", _RecognitionSource)
VersionStatus = resolve_contract_symbol("enums", "VersionStatus", _VersionStatus)
JobStatus = resolve_contract_symbol("enums", "JobStatus", _JobStatus)
IngestStage = resolve_contract_symbol("enums", "IngestStage", _IngestStage)
BatchOutcome = resolve_contract_symbol("enums", "BatchOutcome", _BatchOutcome)
JobType = resolve_contract_symbol("enums", "JobType", _JobType)
AuditOutcome = resolve_contract_symbol("enums", "AuditOutcome", _AuditOutcome)

GRANT_ORDER: dict[str, int] = {
    GrantLevel.READ.value: 1,
    GrantLevel.WRITE.value: 2,
    GrantLevel.MANAGE.value: 3,
}

TERMINAL_RUN_STATUSES = frozenset(
    {
        RunStatus.COMPLETED,
        RunStatus.CANCELLED,
        RunStatus.FAILED,
        RunStatus.TIMEOUT,
    }
)
