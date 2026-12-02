"""授权双路检索的编排与证据读取。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey, fuse_hits

if TYPE_CHECKING:
    from pyknora.contracts.knowledge import ActiveScope
    from pyknora.contracts.runtime import ExecutionBudget


@dataclass(frozen=True, slots=True)
class Excerpt:
    source: SourceKey
    text: str
    title: str
    locator: SourceLocator


class RetrievalService:
    def __init__(
        self,
        embed_query: Callable[[ActiveScope, str, ExecutionBudget], Awaitable[EmbeddingBatch]],
        recall: Callable[[ActiveScope, str, EmbeddingBatch], Awaitable[list[IndexHit]]],
        read_excerpt: Callable[[ActiveScope, SourceKey], Awaitable[Excerpt | None]],
        limit: int = 10,
    ) -> None:
        if limit < 1:
            raise ValueError("检索结果数量上限必须为正")
        self._embed_query = embed_query
        self._recall = recall
        self._read_excerpt = read_excerpt
        self._limit = limit

    async def hybrid_search(
        self, scope: ActiveScope, query: str, budget: ExecutionBudget
    ) -> list[Evidence]:
        auth = scope.scope
        query = query.strip()
        if not query or not auth.kb_ids or auth.action != "READ":
            return []

        batch = await self._embed_query(scope, query, budget)
        if len(batch.vectors) != 1:
            raise ValueError("检索只接受一个问题向量")

        hits = await self._recall(scope, query, batch)
        allowed_kbs = set(auth.kb_ids)
        workspace_id = auth.context.workspace_id
        scoped_hits = [
            hit
            for hit in hits
            if hit.source.workspace_id == workspace_id and hit.source.kb_id in allowed_kbs
        ]
        evidence = []
        for source, score in fuse_hits(scoped_hits):
            excerpt = await self._read_excerpt(scope, source)
            if excerpt is None or excerpt.source != source:
                continue
            evidence.append(
                Evidence(
                    ref=SourceRef(**source._asdict()),
                    text=excerpt.text,
                    title=excerpt.title,
                    locator=excerpt.locator,
                    score=score,
                    rank=len(evidence) + 1,
                )
            )
            if len(evidence) == self._limit:
                break
        return evidence
