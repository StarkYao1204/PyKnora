"""Deterministic in-memory FakeModelProviderPort aligned with ModelProviderPort protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

from pyknora.contracts.runtime import CancelSignal
from pyknora.devtools.compat.clock import FakeClock
from pyknora.devtools.compat.dtos import (
    AuthContext,
    EmbeddingBatch,
    EmbeddingMigrationPlan,
    ExecutionContext,
    ModelRuntime,
    ProbeResult,
)
from pyknora.devtools.compat.enums import ModelType
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector
from pyknora.devtools.fakes.model_config import FakeModelConfigPort
from pyknora.devtools.fakes.vectors import deterministic_vector


class FakeModelProviderPort:
    """Deterministic Fake implementing ModelProviderPort (probe + embed_texts)."""

    def __init__(
        self,
        model_config: FakeModelConfigPort,
        *,
        clock: FakeClock | None = None,
        fault_injector: FaultInjector | None = None,
        default_dimension: int = 384,
    ) -> None:
        self._model_config = model_config
        self._clock = clock or FakeClock()
        self._faults = fault_injector or FaultInjector()
        self._default_dimension = default_dimension

    async def probe(
        self,
        runtime: ModelRuntime,
    ) -> ProbeResult:
        self._faults.maybe_trigger("ModelProviderPort", "probe")
        dim = (
            runtime.embedding_dimension or self._default_dimension
            if runtime.model_type == ModelType.EMBEDDING
            else None
        )
        return ProbeResult(
            ok=True,
            latency_ms=12,
            checked_at=self._clock.now(),
            embedding_dimension=dim,
            failure=None,
        )

    async def embed_texts(
        self,
        ctx: ExecutionContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> EmbeddingBatch:
        special_fault = self._faults.maybe_trigger("ModelProviderPort", "embed_texts")
        runtime = await self._model_config.get_runtime(
            ctx.auth.workspace_id,
            ModelType.EMBEDDING,
            migration_plan=migration_plan,
        )
        expected_dim = runtime.embedding_dimension
        if expected_dim is None:
            raise DomainError(
                "MODEL_PROBE_REQUIRED",
                "Embedding config lacks probed dimension.",
            )

        if special_fault is not None and special_fault.error_code == "DIM_MISMATCH":
            bad_dim = special_fault.override_dimension or (expected_dim + 1)
            raise DomainError(
                "UPSTREAM_BAD_RESPONSE",
                f"Embedding dimension mismatch: expected {expected_dim}, got {bad_dim}.",
                retryable=False,
                details={
                    "expected_dimension": expected_dim,
                    "actual_dimension": bad_dim,
                },
            )

        vectors = [
            deterministic_vector(runtime.model_config_id, expected_dim, text) for text in texts
        ]
        return EmbeddingBatch(
            model_config_id=runtime.model_config_id,
            dimension=expected_dim,
            vectors=vectors,
        )

    async def stream_chat(
        self,
        ctx: AuthContext,
        input: object,
        cancel: CancelSignal,
    ) -> AsyncIterator[object]:
        """精简桩：问答流式行为属 M6（C 的 M1），此处仅满足端口签名，不产出增量。"""
        del ctx, input, cancel
        for item in ():
            yield item

    async def rerank(
        self,
        ctx: AuthContext,
        query: str,
        candidates: Sequence[object],
    ) -> list[object]:
        """精简桩：重排行为属 M5/M6（C 的 M1），此处确定性透传候选以满足签名。"""
        del ctx, query
        return list(candidates)
