"""精简范围的 C 域跨域端口。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from pyknora.contracts.model_config import EmbeddingMigrationPlan
from pyknora.contracts.qa import EmbeddingBatch, Evidence, SearchEntry

if TYPE_CHECKING:
    from pyknora.contracts.knowledge import ActiveScope, AttemptRef, VersionRef
    from pyknora.contracts.runtime import ExecutionBudget, ExecutionContext


class IndexWritePort(Protocol):
    async def upsert_pending(
        self,
        attempt: AttemptRef,
        entries: Sequence[SearchEntry],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> int: ...

    async def delete_version(self, ref: VersionRef, tx: object) -> int: ...


class ModelProviderPort(Protocol):
    async def embed_texts(
        self,
        ctx: ExecutionContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> EmbeddingBatch: ...


class RetrievalPort(Protocol):
    async def hybrid_search(
        self, scope: ActiveScope, query: str, budget: ExecutionBudget
    ) -> list[Evidence]: ...
