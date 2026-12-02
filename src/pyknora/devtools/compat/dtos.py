"""契约再导出门面：全量采纳真实契约后，compat 仅保留稳定 import 路径，不再定义镜像。

所有 DTO 直接来自 ``pyknora.contracts.*``（唯一事实来源）。本文件只做再导出，
方便 devtools 内部既有 import 路径不变；新增类型请改真实契约文件。
"""

from __future__ import annotations

from pyknora.contracts.common import ApiResponse as ApiResponseEnvelope
from pyknora.contracts.identity import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    KbGrantView,
)
from pyknora.contracts.knowledge import (
    ActiveScope,
    AttemptRef,
    HighlightRange,
    JobPayloadV1,
    SourceExcerpt,
    SourceLocator,
    SourceRef,
    VersionRef,
)
from pyknora.contracts.models import (
    EmbeddingBatch,
    EmbeddingMigrationPlan,
    ModelConfigView,
    ModelRuntime,
    ProbeResult,
)
from pyknora.contracts.retrieval import Evidence, SearchEntry
from pyknora.contracts.runtime import (
    AuditEventInput,
    AuditEventView,
    ExecutionBudget,
    ExecutionContext,
    RunOutcome,
    RunStartSpec,
    RunView,
)

__all__ = [
    "ActiveScope",
    "ApiResponseEnvelope",
    "AttemptRef",
    "AuditEventInput",
    "AuditEventView",
    "AuthContext",
    "AuthPrincipal",
    "AuthorizedScope",
    "EmbeddingBatch",
    "EmbeddingMigrationPlan",
    "Evidence",
    "ExecutionBudget",
    "ExecutionContext",
    "HighlightRange",
    "JobPayloadV1",
    "KbGrantView",
    "ModelConfigView",
    "ModelRuntime",
    "ProbeResult",
    "RunOutcome",
    "RunStartSpec",
    "RunView",
    "SearchEntry",
    "SourceExcerpt",
    "SourceLocator",
    "SourceRef",
    "VersionRef",
]
