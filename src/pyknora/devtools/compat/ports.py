"""Protocol port mirrors for the 7 streamlined internal ports (aligned with 01 §5)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from pyknora.devtools.compat.dtos import (
    ActiveScope,
    AttemptRef,
    AuditEventInput,
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    EmbeddingBatch,
    EmbeddingMigrationPlan,
    Evidence,
    ExecutionBudget,
    ExecutionContext,
    KbGrantView,
    ModelRuntime,
    ProbeResult,
    RunOutcome,
    RunStartSpec,
    RunView,
    SearchEntry,
    SourceExcerpt,
    SourceRef,
    VersionRef,
)
from pyknora.devtools.compat.enums import GrantLevel, ModelType
from pyknora.devtools.compat.loader import resolve_contract_symbol


@runtime_checkable
class _AuthzPort(Protocol):
    async def resolve(
        self,
        principal: AuthPrincipal,
        workspace_id: UUID,
        request_id: UUID,
    ) -> AuthContext: ...

    async def require_kbs(
        self,
        ctx: AuthContext,
        kb_ids: Sequence[UUID],
        action: GrantLevel,
    ) -> AuthorizedScope: ...

    async def recheck_actor(
        self,
        workspace_id: UUID,
        user_id: UUID,
        kb_ids: Sequence[UUID],
        action: GrantLevel,
        tx: Any = None,
    ) -> AuthorizedScope: ...

    async def grant_creator(
        self,
        ctx: AuthContext,
        kb_id: UUID,
        tx: Any = None,
    ) -> KbGrantView: ...


@runtime_checkable
class _ModelConfigPort(Protocol):
    async def get_runtime(
        self,
        workspace_id: UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> ModelRuntime: ...


@runtime_checkable
class _RunPort(Protocol):
    async def start(
        self,
        spec: RunStartSpec,
        tx: Any = None,
    ) -> RunView: ...

    async def finish(
        self,
        ctx: AuthContext,
        run_id: UUID,
        outcome: RunOutcome,
        tx: Any = None,
    ) -> RunView: ...

    async def cancel_requested(
        self,
        ctx: AuthContext,
        run_id: UUID,
    ) -> bool: ...

    async def audit(
        self,
        event: AuditEventInput,
        tx: Any = None,
    ) -> None: ...


@runtime_checkable
class _ContentReader(Protocol):
    async def active_scope(
        self,
        scope: AuthorizedScope,
        tx: Any = None,
    ) -> ActiveScope: ...

    async def get_excerpt(
        self,
        ctx: AuthContext,
        source_ref: SourceRef,
    ) -> SourceExcerpt: ...


@runtime_checkable
class _IndexWritePort(Protocol):
    async def upsert_pending(
        self,
        attempt: AttemptRef,
        entries: Sequence[SearchEntry],
        tx: Any = None,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> int: ...

    async def delete_version(
        self,
        ref: VersionRef,
        tx: Any = None,
    ) -> int: ...


@runtime_checkable
class _ModelProviderPort(Protocol):
    async def probe(
        self,
        runtime: ModelRuntime,
    ) -> ProbeResult: ...

    async def embed_texts(
        self,
        ctx: ExecutionContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> EmbeddingBatch: ...


@runtime_checkable
class _RetrievalPort(Protocol):
    async def hybrid_search(
        self,
        scope: ActiveScope,
        query: str,
        budget: ExecutionBudget,
    ) -> list[Evidence]: ...


AuthzPort = resolve_contract_symbol("ports", "AuthzPort", _AuthzPort)
ModelConfigPort = resolve_contract_symbol("ports", "ModelConfigPort", _ModelConfigPort)
RunPort = resolve_contract_symbol("ports", "RunPort", _RunPort)
ContentReader = resolve_contract_symbol("ports", "ContentReader", _ContentReader)
IndexWritePort = resolve_contract_symbol("ports", "IndexWritePort", _IndexWritePort)
ModelProviderPort = resolve_contract_symbol(
    "ports", "ModelProviderPort", _ModelProviderPort
)
RetrievalPort = resolve_contract_symbol("ports", "RetrievalPort", _RetrievalPort)

STREAMLINED_PORTS: dict[str, type[Any]] = {
    "AuthzPort": AuthzPort,
    "ModelConfigPort": ModelConfigPort,
    "RunPort": RunPort,
    "ContentReader": ContentReader,
    "IndexWritePort": IndexWritePort,
    "ModelProviderPort": ModelProviderPort,
    "RetrievalPort": RetrievalPort,
}
