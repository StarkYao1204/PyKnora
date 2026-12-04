"""授权双路检索的编排、证据读取与精排降级。

链路：双路召回 → 按片段去重 + RRF → 候选池读原文（二次鉴权）→ Reranker 精排
（失败降级为纯 RRF）→ 按模式阈值筛选 → 截断并重编号。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter
from typing import TYPE_CHECKING, Literal

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.retrieval.fusion import DEFAULT_RRF_K, IndexHit, SourceKey, fuse_hits
from pyknora.modules.retrieval.rerank import RerankCall, RerankOutcome, rerank_with_fallback

if TYPE_CHECKING:
    from pyknora.contracts.knowledge import ActiveScope
    from pyknora.contracts.runtime import ExecutionBudget

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Excerpt:
    source: SourceKey
    text: str
    title: str
    locator: SourceLocator


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    """一次检索的诊断信息：走了哪条路径、有没有降级、各阶段条数。"""

    mode: Literal["RERANK", "RRF_ONLY"]
    degraded_reason: str | None
    rrf_candidates: int
    rerank_candidates: int
    evidence_count: int
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class RetrievalOutcome:
    evidence: list[Evidence]
    trace: RetrievalTrace


def _elapsed_ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)


class RetrievalService:
    def __init__(
        self,
        embed_query: Callable[[ActiveScope, str, ExecutionBudget], Awaitable[EmbeddingBatch]],
        recall: Callable[[ActiveScope, str, EmbeddingBatch], Awaitable[list[IndexHit]]],
        read_excerpt: Callable[[ActiveScope, SourceKey], Awaitable[Excerpt | None]],
        limit: int = 10,
        *,
        rerank: RerankCall | None = None,
        rrf_k: int = DEFAULT_RRF_K,
        candidate_pool: int = 30,
        rerank_top_n: int = 20,
        rerank_timeout_s: float = 3.0,
        min_score: float = 0.0,
        rrf_min_score: float = 0.0,
        rerank_relative_floor: float = 0.0,
        vector_weight: float = 1.0,
        keyword_weight: float = 1.0,
        rerank_enabled: bool = True,
        rewrite: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        if limit < 1:
            raise ValueError("检索结果数量上限必须为正")
        if rrf_k < 1:
            raise ValueError("RRF 平滑常数必须为正")
        if rerank_timeout_s <= 0:
            raise ValueError("精排预算必须为正")
        if not 0.0 <= rerank_relative_floor <= 1.0:
            raise ValueError("精排相对下限必须落在 0~1 之间")
        if vector_weight < 0 or keyword_weight < 0:
            raise ValueError("路由权重不能为负")
        if vector_weight == 0 and keyword_weight == 0:
            raise ValueError("向量权重与关键词权重不能同时为 0")
        self._embed_query = embed_query
        self._recall = recall
        self._read_excerpt = read_excerpt
        self._limit = limit
        self._rerank = rerank if rerank_enabled else None
        self._rrf_k = rrf_k
        self._rerank_timeout_s = rerank_timeout_s
        # 两个阈值量纲不同：精排为 0~1 相关度，降级为 1/(k+rank) 的 RRF 分。
        self._min_score = min_score
        self._rrf_min_score = rrf_min_score
        self._rerank_relative_floor = rerank_relative_floor
        self._vector_weight = vector_weight
        self._keyword_weight = keyword_weight
        self._rewrite = rewrite
        # 精排需要原文，读取条数随之放大；关闭精排时只读 top_k，避免无意义读取。
        pool = max(candidate_pool, limit)
        self._read_limit = (
            min(pool, max(rerank_top_n, limit)) if self._rerank is not None else limit
        )

    async def hybrid_search(
        self, scope: ActiveScope, query: str, budget: ExecutionBudget
    ) -> list[Evidence]:
        """兼容入口：只返回证据，丢弃诊断信息。"""
        return (await self.search(scope, query, budget)).evidence

    async def search(
        self, scope: ActiveScope, query: str, budget: ExecutionBudget
    ) -> RetrievalOutcome:
        started = perf_counter()
        auth = scope.scope
        query = query.strip()

        def stopped(reason: str) -> RetrievalOutcome:
            return RetrievalOutcome(
                evidence=[],
                trace=RetrievalTrace(
                    mode="RRF_ONLY",
                    degraded_reason=reason,
                    rrf_candidates=0,
                    rerank_candidates=0,
                    evidence_count=0,
                    elapsed_ms=_elapsed_ms(started),
                ),
            )

        if not query or not auth.kb_ids or auth.action != "READ":
            return stopped("NO_SCOPE")

        if self._rewrite is not None:
            try:
                rewritten = (await self._rewrite(query)).strip()
                if rewritten:
                    query = rewritten
            except Exception:  # noqa: BLE001 - 改写失败回退原查询，不影响问答
                logger.warning("查询改写失败，回退原查询", exc_info=True)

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
        fused = fuse_hits(
            scoped_hits,
            k=self._rrf_k,
            vector_weight=self._vector_weight,
            keyword_weight=self._keyword_weight,
        )
        if not fused:
            return stopped("NO_CANDIDATES")
        rrf_scores = dict(fused)

        excerpts: list[Excerpt] = []
        for source, _ in fused[: self._read_limit]:
            excerpt = await self._read_excerpt(scope, source)
            if excerpt is None or excerpt.source != source:
                continue
            excerpts.append(excerpt)
        if not excerpts:
            return stopped("NO_CANDIDATES")

        reranked = await rerank_with_fallback(
            self._rerank,
            workspace_id,
            query,
            [excerpt.text for excerpt in excerpts],
            timeout_s=self._rerank_timeout_s,
        )
        selected = self._select(excerpts, rrf_scores, reranked)[: self._limit]
        evidence = [
            Evidence(
                ref=SourceRef(**excerpt.source._asdict()),
                text=excerpt.text,
                title=excerpt.title,
                locator=excerpt.locator,
                score=float(score),
                rank=rank,
            )
            for rank, (excerpt, score) in enumerate(selected, start=1)
        ]
        return RetrievalOutcome(
            evidence=evidence,
            trace=RetrievalTrace(
                mode=reranked.mode,
                degraded_reason=reranked.reason,
                rrf_candidates=len(fused),
                rerank_candidates=len(excerpts),
                evidence_count=len(evidence),
                elapsed_ms=_elapsed_ms(started),
            ),
        )

    def _select(
        self,
        excerpts: list[Excerpt],
        rrf_scores: dict[SourceKey, float],
        reranked: RerankOutcome,
    ) -> list[tuple[Excerpt, float]]:
        """按当前模式的分数排序，并套用该模式自己的阈值。"""
        if reranked.scores is not None:
            pairs = list(zip(excerpts, reranked.scores, strict=True))
            threshold = self._min_score
        else:
            pairs = [(excerpt, rrf_scores[excerpt.source]) for excerpt in excerpts]
            threshold = self._rrf_min_score
        # 稳定排序：分数并列时保留 RRF 的原始名次。
        pairs.sort(key=lambda item: -item[1])
        if reranked.scores is not None and pairs and self._rerank_relative_floor > 0:
            # 精排分数只在单次请求内可比，绝对阈值会随问题难度整体漂移，
            # 因此再叠加一层「相对本次 top1」的下限，两者取高。
            threshold = max(threshold, self._rerank_relative_floor * pairs[0][1])
        return [(excerpt, score) for excerpt, score in pairs if score >= threshold]
