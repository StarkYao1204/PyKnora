"""使用模拟配置端口校验精简版 Embedding。"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import ValidationError

from pyknora.contracts.models import EmbeddingBatch, EmbeddingMigrationPlan
from pyknora.modules.models.providers.embeddings import EmbeddingProvider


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

    async def test_http_embeddings_are_sent_in_batches_of_ten(self):
        """百炼单次最多 10 条：12 条输入必须拆成 10 + 2 两批，且顺序不变。"""
        from pydantic import SecretStr

        self.runtime.provider = "openai_compatible"
        self.runtime.endpoint = "https://example.com/v1"
        self.runtime.api_key = SecretStr("key")
        self.runtime.timeout_ms = 30000
        self.runtime.embedding_dimension = None

        def fake_response(payload):
            return SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {
                    "data": [
                        {
                            "index": i,
                            "embedding": [float(text.removeprefix("第").removesuffix("条")), 1.0],
                        }
                        for i, text in enumerate(payload["input"])
                    ]
                },
            )

        client = AsyncMock()
        client.post = AsyncMock(side_effect=lambda url, json, headers: fake_response(json))
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        texts = [f"第{i}条" for i in range(12)]
        with patch(
            "pyknora.modules.models.providers.embeddings.httpx.AsyncClient", return_value=client
        ):
            result = await self.provider.embed_texts(self.ctx, texts)

        self.assertEqual([len(call.kwargs["json"]["input"]) for call in client.post.await_args_list], [10, 2])
        self.assertEqual(result.vectors, [[float(i), 1.0] for i in range(12)])
        self.assertEqual(result.dimension, 2)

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
