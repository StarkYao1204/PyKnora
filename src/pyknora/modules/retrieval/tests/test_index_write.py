"""覆盖原子写入的边界校验及 SQL 参数。"""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from pydantic import ValidationError

from pyknora.contracts.errors import DomainError
from pyknora.contracts.knowledge import SourceRef, VersionRef
from pyknora.contracts.retrieval import SearchEntry
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter


class IndexWriterTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tx = object()
        self.generation_id = uuid4()
        self.entry = SearchEntry(
            ref=SourceRef(
                workspace_id=uuid4(),
                kb_id=uuid4(),
                document_id=uuid4(),
                version_id=uuid4(),
                chunk_id=uuid4(),
            ),
            embedding_config_id=uuid4(),
            dimension=3,
            embedding=[0.8, 0.1, 0.1],
            keyword_tokens=["差旅", "住宿"],
        )
        self.attempt = SimpleNamespace(
            workspace_id=self.entry.ref.workspace_id,
            target_id=self.entry.ref.version_id,
        )
        self.connection = AsyncMock()
        self.connection.execute.return_value = Mock()
        self.connection.execute.return_value.scalar_one.return_value = 1
        self.connection_for = Mock(return_value=self.connection)
        self.assert_current_attempt = AsyncMock()
        self.writer = PostgresIndexWriter(self.connection_for, self.assert_current_attempt)

    async def test_same_chunk_uses_same_conflict_key_and_preserves_caller_transaction(
        self,
    ):
        for _ in range(2):
            self.assertEqual(
                await self.writer.upsert_pending(
                    self.attempt, self.generation_id, [self.entry], self.tx
                ),
                1,
            )

        self.assertEqual(self.assert_current_attempt.await_count, 2)
        self.assert_current_attempt.assert_awaited_with(self.attempt, self.entry, self.tx)
        self.connection_for.assert_called_with(self.tx)
        calls = self.connection.execute.await_args_list
        sql, parameters = calls[0].args
        self.assertIn(
            "ON CONFLICT (generation_id, version_id, chunk_id)",
            str(sql),
        )
        self.assertIn("to_tsvector", str(sql))
        self.assertIn("jsonb_to_record(batch.ref)", str(sql))
        self.assertIn("generation.workspace_id = source.workspace_id", str(sql))
        self.assertIn("generation.kb_id = source.kb_id", str(sql))
        self.assertEqual(parameters["generation_id"], self.generation_id)
        self.assertEqual(parameters, calls[1].args[1])
        self.assertEqual(json.loads(parameters["entries"]), [self.entry.model_dump(mode="json")])
        self.connection.commit.assert_not_awaited()

    async def test_stale_attempt_stops_before_writing(self):
        self.assert_current_attempt.side_effect = ValueError("过期任务")
        with self.assertRaisesRegex(ValueError, "过期任务"):
            await self.writer.upsert_pending(
                self.attempt, self.generation_id, [self.entry], self.tx
            )
        self.connection.execute.assert_not_awaited()

    async def test_rejects_a_batch_without_a_matching_writable_generation(self):
        """没写全时分两种原因：配置对不上要迁移，代次刚切换则可重试。"""
        mismatched = Mock()
        mismatched.mappings.return_value.first.return_value = {
            "status": "ACTIVE",
            "embedding_config_id": str(uuid4()),
        }
        self.connection.execute.side_effect = [
            Mock(scalar_one=Mock(return_value=0)),
            mismatched,
        ]
        with self.assertRaises(DomainError) as raised:
            await self.writer.upsert_pending(
                self.attempt, self.generation_id, [self.entry], self.tx
            )
        self.assertEqual(raised.exception.code, "MODEL_MIGRATION_REQUIRED")
        self.assertFalse(raised.exception.retryable)
        self.connection.commit.assert_not_awaited()

        switched = Mock()
        switched.mappings.return_value.first.return_value = {"status": "RETIRED"}
        self.connection.execute.side_effect = [
            Mock(scalar_one=Mock(return_value=0)),
            switched,
        ]
        with self.assertRaises(DomainError) as raised:
            await self.writer.upsert_pending(
                self.attempt, self.generation_id, [self.entry], self.tx
            )
        self.assertTrue(raised.exception.retryable)

    async def test_rejects_cross_workspace_mixed_version_and_duplicate_chunks(self):
        batches = (
            [
                self.entry.model_copy(
                    update={"ref": self.entry.ref.model_copy(update={"workspace_id": uuid4()})}
                )
            ],
            [
                self.entry,
                self.entry.model_copy(
                    update={"ref": self.entry.ref.model_copy(update={"version_id": uuid4()})}
                ),
            ],
            [self.entry, self.entry],
        )
        for batch in batches:
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                await self.writer.upsert_pending(self.attempt, self.generation_id, batch, self.tx)
        self.assert_current_attempt.assert_not_awaited()
        self.connection.execute.assert_not_awaited()

    async def test_delete_binds_full_version_identity(self):
        ref = VersionRef.model_validate(self.entry.ref.model_dump(exclude={"chunk_id"}))
        result = await self.writer.delete_version(ref, self.tx, generation_id=self.generation_id)
        self.assertEqual(result, 1)
        sql, parameters = self.connection.execute.await_args.args
        fields = ("workspace_id", "kb_id", "document_id", "version_id")
        self.assertEqual(
            parameters,
            {field: getattr(ref, field) for field in fields}
            | {"generation_id": self.generation_id},
        )
        for field in (*fields, "generation_id"):
            self.assertIn(f"{field} = :{field}", str(sql))
        self.connection.commit.assert_not_awaited()

    def test_search_entry_rejects_wrong_dimension_and_non_finite_elements(self):
        for invalid_vector in (
            [0.8, 0.1],
            [0.8, 0.1, float("nan")],
            [0.8, "0.1", 0.1],
            [0.8, True, 0.1],
        ):
            payload = self.entry.model_dump() | {"embedding": invalid_vector}
            with (
                self.subTest(vector=invalid_vector),
                self.assertRaises(ValidationError),
            ):
                SearchEntry.model_validate(payload)
