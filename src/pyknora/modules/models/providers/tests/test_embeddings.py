"""使用模拟配置端口校验精简版 Embedding。"""

import unittest.mock
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
from pydantic import SecretStr, ValidationError

from pyknora.contracts.errors import DomainError
from pyknora.contracts.models import EmbeddingBatch, EmbeddingMigrationPlan, ModelRuntime
from pyknora.modules.models.providers import embeddings as embeddings_module
from pyknora.modules.models.providers.embeddings import EmbeddingProvider, _batches


class EmbeddingTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.workspace_id = uuid4()
        self.ctx = SimpleNamespace(workspace_id=self.workspace_id)
        self.runtime = SimpleNamespace(
            workspace_id=self.workspace_id,
            model_config_id=uuid4(),
            model_type="EMBEDDING",
            provider="mock",
            embedding_dimension=3,
        )
        self.get_runtime = AsyncMock(return_value=self.runtime)
        self.provider = EmbeddingProvider(self.get_runtime)

    async def test_preserves_order_and_config_binding(self):
        first = await self.provider.embed_texts(self.ctx, ["差旅", "住宿"])
        second = await self.provider.embed_texts(self.ctx, ["住宿", "差旅"])
        self.assertEqual(first.vectors, second.vectors[::-1])
        self.assertEqual(first.dimension, 3)
        self.assertEqual(first.model_config_id, self.runtime.model_config_id)
        self.assertTrue(all(len(vector) == 3 for vector in first.vectors))
        self.get_runtime.assert_awaited_with(self.workspace_id, "EMBEDDING", None)

    async def test_config_switch_changes_id_and_dimension(self):
        first = await self.provider.embed_texts(self.ctx, ["差旅"])
        self.runtime.model_config_id = uuid4()
        self.runtime.embedding_dimension = 5
        second = await self.provider.embed_texts(self.ctx, ["差旅"])
        self.assertNotEqual(first.model_config_id, second.model_config_id)
        self.assertEqual(len(second.vectors[0]), 5)

    async def test_runtime_without_dimension_is_rejected(self):
        self.runtime.embedding_dimension = None
        with self.assertRaisesRegex(ValueError, "探测维度"):
            await self.provider.embed_texts(self.ctx, ["差旅"])

    async def test_runtime_from_another_workspace_is_rejected(self):
        self.runtime.workspace_id = uuid4()
        with self.assertRaisesRegex(ValueError, "工作区"):
            await self.provider.embed_texts(self.ctx, ["差旅"])

    async def test_migration_runtime_must_match_the_plan(self):
        plan = EmbeddingMigrationPlan(
            plan_id=uuid4(),
            workspace_id=self.workspace_id,
            from_config_id=self.runtime.model_config_id,
            to_config_id=uuid4(),
            active_version_snapshot_sha256="a" * 64,
            created_at=datetime.now(UTC),
        )
        with self.assertRaisesRegex(ValueError, "迁移计划目标"):
            await self.provider.embed_texts(self.ctx, ["差旅"], plan)
        self.runtime.model_config_id = plan.to_config_id
        result = await self.provider.embed_texts(self.ctx, ["差旅"], plan)
        self.assertEqual(result.model_config_id, plan.to_config_id)
        self.get_runtime.assert_awaited_with(self.workspace_id, "EMBEDDING", plan)

    def test_embedding_batches_respect_upstream_limits(self):
        """单批不超过 10 条、6000 字符，且不丢条目、保持顺序。"""
        texts = [f"{index:02d}-" + "字" * 800 for index in range(25)]
        batches = _batches(texts)
        self.assertEqual([item for batch in batches for item in batch], texts)
        self.assertTrue(all(len(batch) <= 10 for batch in batches))
        self.assertTrue(all(sum(len(item) for item in batch) <= 6000 for batch in batches))
        self.assertGreater(len(batches), 1)

    def test_batch_rejects_wrong_dimension(self):
        with self.assertRaises(ValidationError):
            EmbeddingBatch(
                model_config_id=self.runtime.model_config_id,
                dimension=3,
                vectors=[[0.1, 0.2, 0.3], [0.4, 0.5]],
            )

    def test_batch_rejects_numeric_strings_and_boolean_values(self):
        for dimension, vectors in (
            ("3", [[0.1, 0.2, 0.3]]),
            (3, [["0.1", 0.2, 0.3]]),
            (3, [[True, 0.2, 0.3]]),
        ):
            with (
                self.subTest(dimension=dimension, vectors=vectors),
                self.assertRaises(ValidationError),
            ):
                EmbeddingBatch(
                    model_config_id=self.runtime.model_config_id,
                    dimension=dimension,
                    vectors=vectors,
                )

    def test_migration_time_requires_timezone_and_serializes_as_utc(self):
        fields = {
            "plan_id": uuid4(),
            "workspace_id": self.workspace_id,
            "from_config_id": self.runtime.model_config_id,
            "to_config_id": uuid4(),
            "active_version_snapshot_sha256": "a" * 64,
        }
        for value in (datetime(2026, 12, 1), "2026-12-01T00:00:00", 1796083200):
            with self.subTest(created_at=value), self.assertRaises(ValidationError):
                EmbeddingMigrationPlan.model_validate({**fields, "created_at": value})

        plan = EmbeddingMigrationPlan.model_validate(
            {**fields, "created_at": "2026-12-01T08:00:00+08:00"}
        )
        self.assertEqual(plan.model_dump(mode="json")["created_at"], "2026-12-01T00:00:00Z")


class UpstreamStatusTests(IsolatedAsyncioTestCase):
    """上游返回非 2xx：限流与服务端故障要带上 retryable，其余是请求本身的问题。"""

    def _runtime(self) -> ModelRuntime:
        return ModelRuntime(
            workspace_id=uuid4(),
            model_config_id=uuid4(),
            model_type="EMBEDDING",
            config_version=1,
            provider="openai_compatible",
            endpoint="https://embedding.invalid/v1",
            model_name="m",
            api_key=SecretStr("k"),
            timeout_ms=5000,
        )

    async def test_rate_limit_and_server_errors_are_retryable(self) -> None:
        for status in (429, 500, 503):
            with self.subTest(status=status):
                transport = httpx.MockTransport(
                    lambda request, code=status: httpx.Response(code, json={"error": "x"})
                )
                with unittest.mock.patch.object(
                    embeddings_module.httpx,
                    "AsyncClient",
                    partial(httpx.AsyncClient, transport=transport),
                ):
                    with self.assertRaises(DomainError) as raised:
                        await embeddings_module._embed_openai_compatible(self._runtime(), ["a"])
                self.assertTrue(raised.exception.retryable)
                self.assertEqual(raised.exception.code, "UPSTREAM_UNAVAILABLE")
                # 上游错误体可能带密钥片段，不能进给用户的文案。
                self.assertNotIn("x", raised.exception.message)

    async def test_client_errors_are_permanent(self) -> None:
        transport = httpx.MockTransport(
            lambda request: httpx.Response(401, json={"error": "bad key"})
        )
        with unittest.mock.patch.object(
            embeddings_module.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport)
        ):
            with self.assertRaises(DomainError) as raised:
                await embeddings_module._embed_openai_compatible(self._runtime(), ["a"])
        self.assertFalse(raised.exception.retryable)
        self.assertEqual(raised.exception.code, "UPSTREAM_BAD_RESPONSE")
