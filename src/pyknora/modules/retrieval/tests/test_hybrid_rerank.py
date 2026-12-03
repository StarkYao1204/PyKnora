"""验证精排、降级、双阈值与去重行为。"""

import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock
from uuid import UUID

from pyknora.contracts.knowledge import SourceLocator
from pyknora.contracts.models import EmbeddingBatch
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey, fuse_hits
from pyknora.modules.retrieval.service import Excerpt, RetrievalService


def uid(value: int) -> UUID:
    return UUID(int=value)


WORKSPACE, KB = uid(1), uid(3)
CONFIG = uid(5)
SOURCE = SourceKey(WORKSPACE, KB, uid(10), uid(11), uid(12))
SECOND = SourceKey(WORKSPACE, KB, uid(20), uid(21), uid(22))


def key(index: int) -> SourceKey:
    return SourceKey(WORKSPACE, KB, uid(100 + index), uid(200 + index), uid(300 + index))


def scope(kbs=(KB,), action="READ"):
    return SimpleNamespace(
        scope=SimpleNamespace(
            context=SimpleNamespace(workspace_id=WORKSPACE), kb_ids=list(kbs), action=action
        )
    )


def batch() -> EmbeddingBatch:
    return EmbeddingBatch(model_config_id=CONFIG, dimension=3, vectors=[[1.0] * 3])


def excerpt(source: SourceKey, text: str) -> Excerpt:
    return Excerpt(source, text, text, SourceLocator(kind="SECTION", section_path=[text]))


class FusionTests(TestCase):
    def test_k_only_changes_scale(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]

        default = fuse_hits(hits)
        tight = fuse_hits(hits, k=1)

        self.assertEqual([source for source, _ in default], [source for source, _ in tight])
        self.assertAlmostEqual(tight[0][1], 1 / 2)
        self.assertAlmostEqual(tight[1][1], 1 / 3)

    def test_same_chunk_in_both_routes_counts_once_per_route(self):
        hits = [
            IndexHit(SOURCE, "vector", 0.9),
            IndexHit(SOURCE, "keyword", 0.7),
            IndexHit(SOURCE, "keyword", 0.2),
        ]

        fused = fuse_hits(hits)

        self.assertEqual(len(fused), 1)
        self.assertAlmostEqual(fused[0][1], 2 / 61)

    def test_rejects_non_positive_k(self):
        with self.assertRaises(ValueError):
            fuse_hits([], k=0)


class RerankPipelineTests(IsolatedAsyncioTestCase):
    def build(self, hits, texts, rerank, read=None, **kwargs):
        embed_query = AsyncMock(return_value=batch())
        recall = AsyncMock(return_value=hits)

        async def default_read(_, source):
            if source in texts:
                return excerpt(source, texts[source])
            return None

        reader = AsyncMock(side_effect=read or default_read)
        service = RetrievalService(embed_query, recall, reader, rerank=rerank, **kwargs)
        return service, reader

    async def test_rerank_reorders_and_replaces_scores(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def rerank(_, query, documents):
            return [0.2, 0.9]

        service, _ = self.build(
            hits, texts, rerank, limit=2, candidate_pool=2, rerank_top_n=2
        )
        outcome = await service.search(scope(), "住宿", object())

        self.assertEqual(outcome.trace.mode, "RERANK")
        self.assertIsNone(outcome.trace.degraded_reason)
        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence],
            [SECOND.chunk_id, SOURCE.chunk_id],
        )
        self.assertEqual([item.score for item in outcome.evidence], [0.9, 0.2])
        self.assertEqual([item.rank for item in outcome.evidence], [1, 2])

    async def test_missing_rerank_keeps_rrf_order(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        service, _ = self.build(hits, texts, None, limit=2)
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(outcome.trace.mode, "RRF_ONLY")
        self.assertEqual(outcome.trace.degraded_reason, "NOT_CONFIGURED")
        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence],
            [SOURCE.chunk_id, SECOND.chunk_id],
        )

    async def test_timeout_degrades_to_rrf(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def slow(_, query, documents):
            await asyncio.sleep(0.2)
            return [1.0, 0.0]

        service, _ = self.build(
            hits,
            texts,
            slow,
            limit=2,
            candidate_pool=2,
            rerank_top_n=2,
            rerank_timeout_s=0.01,
        )
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(outcome.trace.degraded_reason, "TIMEOUT")
        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence],
            [SOURCE.chunk_id, SECOND.chunk_id],
        )

    async def test_exception_degrades_without_raising(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def broken(_, query, documents):
            raise RuntimeError("上游炸了")

        service, _ = self.build(
            hits, texts, broken, limit=2, candidate_pool=2, rerank_top_n=2
        )
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(outcome.trace.degraded_reason, "ERROR")
        self.assertEqual(len(outcome.evidence), 2)

    async def test_short_and_non_finite_scores_degrade(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def short(_, query, documents):
            return [0.5]

        async def non_finite(_, query, documents):
            return [float("nan"), 0.5]

        for rerank in (short, non_finite):
            with self.subTest(rerank=rerank.__name__):
                service, _ = self.build(
                    hits, texts, rerank, limit=2, candidate_pool=2, rerank_top_n=2
                )
                outcome = await service.search(scope(), "差旅", object())
                self.assertEqual(outcome.trace.degraded_reason, "INVALID_RESPONSE")

    async def test_rerank_threshold_filters_evidence(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def rerank(_, query, documents):
            return [0.8, 0.2]

        service, _ = self.build(
            hits,
            texts,
            rerank,
            limit=2,
            candidate_pool=2,
            rerank_top_n=2,
            min_score=0.5,
        )
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence], [SOURCE.chunk_id]
        )

    async def test_relative_floor_filters_against_top_score(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def rerank(_, query, documents):
            return [0.9, 0.5]

        service, _ = self.build(
            hits,
            texts,
            rerank,
            limit=2,
            candidate_pool=2,
            rerank_top_n=2,
            rerank_relative_floor=0.8,
        )
        outcome = await service.search(scope(), "差旅", object())

        # 阈值 = max(0, 0.8 × 0.9) = 0.72，0.5 被剔除
        self.assertEqual([item.ref.chunk_id for item in outcome.evidence], [SOURCE.chunk_id])

    async def test_absolute_floor_wins_when_higher_than_relative(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def rerank(_, query, documents):
            return [0.9, 0.85]

        service, _ = self.build(
            hits,
            texts,
            rerank,
            limit=2,
            candidate_pool=2,
            rerank_top_n=2,
            min_score=0.88,
            rerank_relative_floor=0.8,
        )
        outcome = await service.search(scope(), "差旅", object())

        # max(0.88, 0.72) = 0.88
        self.assertEqual([item.ref.chunk_id for item in outcome.evidence], [SOURCE.chunk_id])

    async def test_relative_floor_does_not_apply_when_degraded(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        service, _ = self.build(hits, texts, None, limit=2, rerank_relative_floor=0.9)
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(outcome.trace.mode, "RRF_ONLY")
        self.assertEqual(len(outcome.evidence), 2)

    def test_relative_floor_must_stay_within_unit_interval(self):
        for value in (-0.1, 1.1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                RetrievalService(
                    AsyncMock(), AsyncMock(), AsyncMock(), rerank_relative_floor=value
                )

    async def test_rrf_threshold_applies_only_when_degraded(self):
        hits = [
            IndexHit(SOURCE, "vector", 0.9),
            IndexHit(SOURCE, "keyword", 0.9),
            IndexHit(SECOND, "vector", 0.8),
        ]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        service, _ = self.build(hits, texts, None, limit=2, rrf_min_score=0.02)
        outcome = await service.search(scope(), "差旅", object())

        # SOURCE 两路命中约 0.0328，SECOND 单路约 0.0164
        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence], [SOURCE.chunk_id]
        )

    async def test_unreadable_excerpt_is_skipped_before_rerank(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}
        received = []

        async def read(_, source):
            return None if source == SOURCE else excerpt(source, texts[source])

        async def rerank(_, query, documents):
            received.extend(documents)
            return [0.9]

        service, _ = self.build(
            hits, texts, rerank, read=read, limit=2, candidate_pool=2, rerank_top_n=2
        )
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(received, ["住宿标准"])
        self.assertEqual(
            [item.ref.chunk_id for item in outcome.evidence], [SECOND.chunk_id]
        )

    async def test_reads_bounded_by_rerank_top_n(self):
        hits = [IndexHit(key(index), "vector", 1.0 - index * 0.01) for index in range(8)]
        texts = {key(index): f"片段{index}" for index in range(8)}

        async def rerank(_, query, documents):
            return [0.5] * len(documents)

        service, reader = self.build(
            hits, texts, rerank, limit=2, candidate_pool=10, rerank_top_n=3
        )
        await service.search(scope(), "片段", object())

        self.assertEqual(reader.await_count, 3)

    async def test_trace_reports_pipeline_sizes(self):
        hits = [IndexHit(SOURCE, "vector", 0.9), IndexHit(SECOND, "vector", 0.8)]
        texts = {SOURCE: "差旅制度", SECOND: "住宿标准"}

        async def rerank(_, query, documents):
            return [0.9, 0.4]

        service, _ = self.build(
            hits, texts, rerank, limit=2, candidate_pool=2, rerank_top_n=2
        )
        outcome = await service.search(scope(), "差旅", object())

        self.assertEqual(outcome.trace.rrf_candidates, 2)
        self.assertEqual(outcome.trace.rerank_candidates, 2)
        self.assertEqual(outcome.trace.evidence_count, 2)
        self.assertGreaterEqual(outcome.trace.elapsed_ms, 0)

    async def test_missing_scope_short_circuits_all_dependencies(self):
        embed_query = AsyncMock()
        recall = AsyncMock()
        reader = AsyncMock()
        service = RetrievalService(embed_query, recall, reader)

        for allowed, query in (
            (scope(kbs=()), "差旅"),
            (scope(action="WRITE"), "差旅"),
            (scope(), "   "),
        ):
            with self.subTest(query=query):
                outcome = await service.search(allowed, query, object())
                self.assertEqual(outcome.evidence, [])
                self.assertEqual(outcome.trace.degraded_reason, "NO_SCOPE")
        for dependency in (embed_query, recall, reader):
            dependency.assert_not_awaited()

    async def test_hybrid_search_still_returns_plain_evidence(self):
        hits = [IndexHit(SOURCE, "vector", 0.9)]
        texts = {SOURCE: "差旅制度"}

        service, _ = self.build(hits, texts, None, limit=1)
        evidence = await service.hybrid_search(scope(), "差旅", object())

        self.assertEqual([item.ref.chunk_id for item in evidence], [SOURCE.chunk_id])
        self.assertEqual(evidence[0].rank, 1)
