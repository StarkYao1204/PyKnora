"""精简范围的 Embedding 适配，默认使用确定性的 Mock。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from hashlib import shake_256
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID

from pyknora.contracts.model_config import EmbeddingMigrationPlan
from pyknora.contracts.qa import EmbeddingBatch

if TYPE_CHECKING:
    from pyknora.contracts.runtime import ExecutionContext


class EmbeddingRuntime(Protocol):
    workspace_id: UUID
    model_config_id: UUID
    model_type: str
    provider: str
    embedding_dimension: int | None


class EmbeddingProvider:
    def __init__(
        self,
        get_runtime: Callable[
            [UUID, Literal["EMBEDDING"], EmbeddingMigrationPlan | None],
            Awaitable[EmbeddingRuntime],
        ],
    ) -> None:
        self._get_runtime = get_runtime

    async def embed_texts(
        self,
        ctx: ExecutionContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> EmbeddingBatch:
        workspace_id = ctx.auth.workspace_id
        if migration_plan is not None and migration_plan.workspace_id != workspace_id:
            raise ValueError("迁移计划不属于当前工作区")

        runtime = await self._get_runtime(workspace_id, "EMBEDDING", migration_plan)
        if runtime.workspace_id != workspace_id or runtime.model_type != "EMBEDDING":
            raise ValueError("Embedding 配置与当前工作区或模型用途不一致")
        if (
            migration_plan is not None
            and runtime.model_config_id != migration_plan.to_config_id
        ):
            raise ValueError("Embedding 配置与迁移计划目标不一致")
        if runtime.provider.casefold() != "mock":
            raise ValueError("当前适配器需要使用 Mock Embedding 配置")

        dimension = runtime.embedding_dimension
        if dimension is None or dimension <= 0:
            raise ValueError("Embedding 配置缺少有效的探测维度")

        return EmbeddingBatch(
            model_config_id=runtime.model_config_id,
            dimension=dimension,
            vectors=[
                _mock_vector(runtime.model_config_id, text, dimension) for text in texts
            ],
        )


def _mock_vector(config_id: UUID, text: str, dimension: int) -> list[float]:
    seed = config_id.bytes + text.encode("utf-8")
    return [0.5 + value / 255 for value in shake_256(seed).digest(dimension)]
