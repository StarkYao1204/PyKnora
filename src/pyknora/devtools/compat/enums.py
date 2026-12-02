"""枚举再导出门面：直接采用真实 ``pyknora.contracts.enums``，并保留派生常量。"""

from __future__ import annotations

from pyknora.contracts.enums import (
    AuditOutcome,
    BatchOutcome,
    GenerationStatus,
    GrantLevel,
    IngestStage,
    JobStatus,
    JobType,
    ModelConfigStatus,
    ModelType,
    RecognitionSource,
    Role,
    RunKind,
    RunStatus,
    SourceType,
    VersionStatus,
    VersionVerdict,
)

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

__all__ = [
    "GRANT_ORDER",
    "TERMINAL_RUN_STATUSES",
    "AuditOutcome",
    "BatchOutcome",
    "GenerationStatus",
    "GrantLevel",
    "IngestStage",
    "JobStatus",
    "JobType",
    "ModelConfigStatus",
    "ModelType",
    "RecognitionSource",
    "Role",
    "RunKind",
    "RunStatus",
    "SourceType",
    "VersionStatus",
    "VersionVerdict",
]
