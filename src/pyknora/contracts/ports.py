"""12 个跨域 Protocol 端口。

只放签名，DTO 统一从各契约模块导入，避免同名类型出现两份实现。
装配层在 app/container.py 注入真实或 Fake 实现。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Sequence
from typing import Protocol, runtime_checkable

from pyknora.contracts.auth import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    KbGrantView,
)
from pyknora.contracts.enums import GrantLevel, ModelType
from pyknora.contracts.model_config import (
    EmbeddingMigrationPlan,
    ModelRuntime,
    ProbeResult,
)
from pyknora.contracts.runtime import AuditEventInput, RunOutcome, RunStartSpec, RunView


class CancelSignal(Protocol):
    """与已落库取消意图一致的进程内信号。"""

    def is_cancelled(self) -> bool: ...

    async def wait(self) -> None: ...


@runtime_checkable
class AuthzPort(Protocol):
    def resolve(
        self, principal: AuthPrincipal, workspace_id: uuid.UUID, request_id: uuid.UUID
    ) -> Awaitable[AuthContext]: ...

    def require_kbs(
        self, ctx: AuthContext, kb_ids: Sequence[uuid.UUID], action: GrantLevel
    ) -> Awaitable[AuthorizedScope]: ...

    def recheck_actor(
        self,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
        tx: object | None = None,
    ) -> Awaitable[AuthorizedScope]: ...

    def grant_creator(
        self, ctx: AuthContext, kb_id: uuid.UUID, tx: object | None = None
    ) -> Awaitable[KbGrantView]: ...


@runtime_checkable
class ModelConfigPort(Protocol):
    def get_runtime(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[ModelRuntime]: ...


@runtime_checkable
class RunPort(Protocol):
    def start(
        self, spec: RunStartSpec, tx: object | None = None
    ) -> Awaitable[RunView]: ...

    def finish(
        self,
        ctx: AuthContext,
        run_id: uuid.UUID,
        outcome: RunOutcome,
        tx: object | None = None,
    ) -> Awaitable[RunView]: ...

    def cancel_requested(
        self, ctx: AuthContext, run_id: uuid.UUID
    ) -> Awaitable[bool]: ...

    def audit(
        self, event: AuditEventInput, tx: object | None = None
    ) -> Awaitable[None]: ...


@runtime_checkable
class ChatScopePort(Protocol):
    def assert_owner(
        self, workspace_id: uuid.UUID, session_id: uuid.UUID, user_id: uuid.UUID
    ) -> Awaitable[None]: ...


@runtime_checkable
class KnowledgeScopePort(Protocol):
    def find_active_kbs(
        self,
        workspace_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> Awaitable[list[uuid.UUID]]: ...


@runtime_checkable
class ContentReader(Protocol):
    def active_scope(
        self, scope: AuthorizedScope, tx: object | None = None
    ) -> Awaitable[object]: ...

    def get_excerpt(
        self, ctx: AuthContext, source_ref: object
    ) -> Awaitable[object]: ...


@runtime_checkable
class ContentMaintenance(Protocol):
    def schedule_workspace_cleanup(
        self, ctx: AuthContext, workspace_id: uuid.UUID, tx: object | None = None
    ) -> Awaitable[object]: ...


@runtime_checkable
class ModelProviderPort(Protocol):
    def probe(self, runtime: ModelRuntime) -> Awaitable[ProbeResult]: ...

    def stream_chat(
        self, ctx: AuthContext, input: object, cancel: CancelSignal
    ) -> AsyncIterator[object]: ...

    def embed_texts(
        self,
        ctx: AuthContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[object]: ...

    def rerank(
        self, ctx: AuthContext, query: str, candidates: Sequence[object]
    ) -> Awaitable[list[object]]: ...


@runtime_checkable
class IndexWritePort(Protocol):
    def upsert_pending(
        self,
        attempt: object,
        entries: Sequence[object],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[int]: ...

    def delete_version(self, ref: object, tx: object) -> Awaitable[int]: ...


@runtime_checkable
class RetrievalPort(Protocol):
    def hybrid_search(
        self, scope: object, query: str, budget: object
    ) -> Awaitable[list[object]]: ...


@runtime_checkable
class PageQualityPort(Protocol):
    def review_ocr(
        self, page: object, candidate: object, policy: object
    ) -> Awaitable[object]: ...

    def review_vision(
        self, page: object, candidate: object, policy: object
    ) -> Awaitable[object]: ...


@runtime_checkable
class VisionPort(Protocol):
    def recognize(
        self, ctx: AuthContext, page: object, budget: object
    ) -> Awaitable[object]: ...
