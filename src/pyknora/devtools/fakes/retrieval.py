"""Deterministic in-memory FakeRetrievalPort aligned with RetrievalPort protocol."""

from __future__ import annotations

from pyknora.devtools.compat.dtos import ActiveScope, Evidence, ExecutionBudget
from pyknora.devtools.compat.enums import ModelType
from pyknora.devtools.fakes.faults import FaultInjector
from pyknora.devtools.fakes.model_config import FakeModelConfigPort
from pyknora.devtools.fakes.store import InMemoryIndexStore
from pyknora.devtools.fakes.vectors import cosine_similarity, deterministic_vector


class FakeRetrievalPort:
    """Deterministic Fake implementing RetrievalPort.hybrid_search for index verification."""

    def __init__(
        self,
        store: InMemoryIndexStore,
        model_config: FakeModelConfigPort,
        *,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self._store = store
        self._model_config = model_config
        self._faults = fault_injector or FaultInjector()

    async def hybrid_search(
        self,
        scope: ActiveScope,
        query: str,
        budget: ExecutionBudget,
    ) -> list[Evidence]:
        del budget
        self._faults.maybe_trigger("RetrievalPort", "hybrid_search")
        ws_id = scope.scope.context.workspace_id
        allowed_kbs = set(scope.scope.kb_ids)
        active_versions = scope.active_version_ids
        if not active_versions:
            return []

        runtime = await self._model_config.get_runtime(ws_id, ModelType.EMBEDDING)
        active_config_id = runtime.model_config_id
        dim = runtime.embedding_dimension or 384
        query_vec = deterministic_vector(active_config_id, dim, query)
        query_terms = {token.lower() for token in query.split() if token.strip()}

        scored: list[tuple[float, str, Evidence]] = []
        candidates = self._store.list_entries(
            workspace_id=ws_id,
            embedding_config_id=active_config_id,
        )
        for entry in candidates:
            if entry.ref.kb_id not in allowed_kbs:
                continue
            if entry.ref.version_id not in active_versions:
                continue
            chunk = self._store.get_chunk(
                ws_id, entry.ref.version_id, entry.ref.chunk_id
            )
            if chunk is None:
                continue
            vec_score = max(0.0, cosine_similarity(query_vec, entry.embedding))
            entry_tokens = {t.lower() for t in entry.keyword_tokens}
            kw_overlap = (
                len(query_terms & entry_tokens) / len(query_terms)
                if query_terms
                else 0.0
            )
            substring_bonus = (
                0.5 if query.strip() and query.lower() in chunk.text.lower() else 0.0
            )
            combined = round(0.5 * vec_score + 0.5 * kw_overlap + substring_bonus, 6)
            scored.append(
                (
                    combined,
                    str(entry.ref.chunk_id),
                    Evidence(
                        ref=entry.ref,
                        text=chunk.text,
                        locator=chunk.locator,
                        title=chunk.title,
                        score=combined,
                        rank=1,
                    ),
                )
            )

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [
            item[2].model_copy(update={"rank": idx})
            for idx, item in enumerate(scored, start=1)
        ]
