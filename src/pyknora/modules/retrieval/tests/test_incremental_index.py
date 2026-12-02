"""验证索引覆盖、重试、版本级清理和写入回滚。"""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import UUID

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    bindparam,
    create_engine,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError

from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.knowledge import SourceLocator, SourceRef, VersionRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import SearchEntry
from pyknora.modules.retrieval.adapters.index_write import PostgresIndexWriter
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.repository import scoped_entries
from pyknora.modules.retrieval.service import Excerpt, RetrievalService


class IncrementalIndexTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.workspace_id, self.kb_id, self.config_id = (UUID(int=i) for i in (1, 2, 3))
        self.g1, self.g2 = UUID(int=40), UUID(int=41)
        self.travel_v1 = SourceKey(
            self.workspace_id, self.kb_id, UUID(int=10), UUID(int=11), UUID(int=12)
        )
        self.travel_v2 = self.travel_v1._replace(version_id=UUID(int=13), chunk_id=UUID(int=14))
        self.travel_v2_extra = self.travel_v2._replace(chunk_id=UUID(int=15))
        self.transport = SourceKey(
            self.workspace_id, self.kb_id, UUID(int=20), UUID(int=21), UUID(int=22)
        )
        self.versions = {
            self.travel_v1: ("差旅制度", "住宿上限为每天 500 元。"),
            self.travel_v2: ("差旅制度", "住宿上限为每天 550 元。"),
            self.travel_v2_extra: ("差旅制度", "该标准适用于一线城市。"),
            self.transport: ("交通制度", "公共交通按票据实报实销。"),
        }
        self.scope = SimpleNamespace(
            scope=SimpleNamespace(
                context=SimpleNamespace(workspace_id=self.workspace_id),
                kb_ids=[self.kb_id],
                action="READ",
            )
        )
        self.batch = EmbeddingBatch(
            model_config_id=self.config_id, dimension=3, vectors=[[0.8, 0.1, 0.1]]
        )

        metadata = MetaData()
        self.entries = Table(
            "search_entries",
            metadata,
            Column("entry_id", Integer(), primary_key=True),
            *(Column(field, Uuid(), nullable=False) for field in SourceKey._fields),
            Column("generation_id", Uuid()),
            Column("embedding_config_id", Uuid(), nullable=False),
            Column("dimension", Integer(), nullable=False),
            Column("embedding", Text(), nullable=False),
            Column("keyword_tokens", Text(), nullable=False),
            Column("keyword_terms", Text(), nullable=False),
            UniqueConstraint("generation_id", "version_id", "chunk_id"),
        )
        self.documents = Table(
            "documents",
            metadata,
            Column("workspace_id", Uuid(), primary_key=True),
            Column("kb_id", Uuid(), primary_key=True),
            Column("document_id", Uuid(), primary_key=True),
            Column("active_version_id", Uuid(), nullable=False),
        )

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.connection = self.enterContext(engine.begin())
        metadata.create_all(self.connection)
        IndexGeneration.__table__.create(self.connection)
        self.connection.execute(
            IndexGeneration.__table__.insert(),
            [
                {
                    "id": generation_id,
                    "workspace_id": self.workspace_id,
                    "kb_id": self.kb_id,
                    "config_fingerprint": {"embedding_config_id": str(self.config_id)},
                    "fingerprint_sha256": "a" * 64,
                    "status": status,
                }
                for generation_id, status in (
                    (self.g1, GenerationStatus.ACTIVE),
                    (self.g2, GenerationStatus.BUILDING),
                )
            ],
        )
        self.connection.execute(
            self.documents.insert(),
            [
                {
                    "workspace_id": source.workspace_id,
                    "kb_id": source.kb_id,
                    "document_id": source.document_id,
                    "active_version_id": source.version_id,
                }
                for source in (self.travel_v1, self.transport)
            ],
        )
        self.connection.execute(
            self.entries.insert(),
            [
                self.index_row(self.search_entry(source), self.g1)
                for source in (self.travel_v1, self.transport)
            ],
        )

        self.tx = object()
        self.check_attempt = AsyncMock()
        db = SimpleNamespace(execute=self.execute_index_sql)
        self.writer = PostgresIndexWriter(lambda _tx: db, self.check_attempt)
        self.retrieval = RetrievalService(
            AsyncMock(return_value=self.batch), self.recall, self.read_excerpt
        )

    def search_entry(self, source: SourceKey) -> SearchEntry:
        return SearchEntry(
            ref=SourceRef(**source._asdict()),
            embedding_config_id=self.config_id,
            dimension=self.batch.dimension,
            embedding=self.batch.vectors[0],
            keyword_tokens=[self.versions[source][0]],
        )

    @staticmethod
    def index_row(entry: SearchEntry, generation_id: UUID | None = None) -> dict:
        return {
            **entry.ref.model_dump(),
            **entry.model_dump(exclude={"ref", "embedding", "keyword_tokens"}),
            "generation_id": generation_id,
            "embedding": json.dumps(entry.embedding),
            "keyword_tokens": json.dumps(entry.keyword_tokens, ensure_ascii=False),
            "keyword_terms": " ".join(entry.keyword_tokens),
        }

    async def execute_index_sql(self, statement, parameters):
        sql = str(statement)
        if "entries" in parameters:
            payloads = json.loads(parameters["entries"])
            rows = [
                self.index_row(SearchEntry.model_validate(payload), parameters["generation_id"])
                for payload in payloads
            ]
            # 用 SQLite VALUES 代替 PostgreSQL 的 JSONB、vector 和全文转换，
            # 保留生产语句的冲突键及 DO UPDATE 部分。
            _, marker, conflict = sql.partition("ON CONFLICT")
            if not marker:
                raise AssertionError("索引写入必须包含稳定键冲突处理")
            columns = ", ".join(rows[0])
            values = ", ".join(f":{field}" for field in rows[0])
            query = text(
                f"INSERT INTO search_entries ({columns}) VALUES ({values}) "
                f"ON CONFLICT{conflict.split('RETURNING', 1)[0]}"
            )
            query = query.bindparams(
                *(bindparam(field, type_=self.entries.c[field].type) for field in rows[0])
            )
            result = self.connection.execute(query, rows)
        else:
            # PostgreSQL 的写 CTE 外壳由 SQLite 替换，保留实际删除条件。
            _, marker, delete = sql.partition("DELETE FROM")
            if not marker:
                raise AssertionError("索引清理必须使用删除语句")
            query = text(f"DELETE FROM{delete.split('RETURNING', 1)[0]}").bindparams(
                *(bindparam(field, type_=Uuid()) for field in parameters)
            )
            result = self.connection.execute(query, parameters)
        return SimpleNamespace(scalar_one=lambda: result.rowcount)

    async def recall(self, active_scope, _query, query_batch):
        auth = active_scope.scope
        active_versions = select(
            self.documents.c.workspace_id,
            self.documents.c.kb_id,
            self.documents.c.document_id,
            self.documents.c.active_version_id.label("version_id"),
        )
        rows = self.connection.execute(
            scoped_entries(auth.context.workspace_id, auth.kb_ids, active_versions, query_batch)
        ).mappings()
        return [
            IndexHit(SourceKey(*(row[field] for field in SourceKey._fields)), "keyword", 1.0)
            for row in rows
        ]

    async def read_excerpt(self, _scope, source):
        title, excerpt = self.versions[source]
        return Excerpt(
            source,
            excerpt,
            title,
            SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
        )

    def attempt(self, attempt_no: int) -> SimpleNamespace:
        return SimpleNamespace(
            workspace_id=self.workspace_id,
            job_id=UUID(int=30),
            attempt_id=UUID(int=30 + attempt_no),
            attempt_no=attempt_no,
            target_id=self.travel_v2.version_id,
        )

    def publish_v2(self) -> None:
        # Fake 模拟 B 的发布，只修改目标文档的活动版本。
        self.connection.execute(
            self.documents.update()
            .where(
                self.documents.c.workspace_id == self.workspace_id,
                self.documents.c.kb_id == self.kb_id,
                self.documents.c.document_id == self.travel_v1.document_id,
            )
            .values(active_version_id=self.travel_v2.version_id)
        )

    def stored_sources(self) -> list[SourceKey]:
        columns = [self.entries.c[field] for field in SourceKey._fields]
        return [SourceKey(*row) for row in self.connection.execute(select(*columns))]

    async def visible_evidence(self) -> list[tuple]:
        evidence = await self.retrieval.hybrid_search(self.scope, "报销制度", object())
        return [(item.ref.document_id, item.ref.version_id, item.text) for item in evidence]

    def expected(self, source: SourceKey) -> tuple:
        return source.document_id, source.version_id, self.versions[source][1]

    async def test_replacement_is_searchable_only_after_publication(self):
        v1_visible = [self.expected(self.travel_v1), self.expected(self.transport)]
        v2_visible = [self.expected(self.travel_v2), self.expected(self.transport)]
        expected_index = [self.travel_v1, self.travel_v2, self.transport]
        self.assertCountEqual(await self.visible_evidence(), v1_visible)

        attempt = self.attempt(1)
        pending = self.search_entry(self.travel_v2)
        self.assertEqual(await self.writer.upsert_pending(attempt, self.g1, [pending], self.tx), 1)
        self.check_attempt.assert_awaited_once_with(attempt, pending, self.tx)
        self.assertCountEqual(self.stored_sources(), expected_index)
        self.assertCountEqual(await self.visible_evidence(), v1_visible)

        self.publish_v2()
        self.assertCountEqual(await self.visible_evidence(), v2_visible)
        self.assertCountEqual(self.stored_sources(), expected_index)

    async def test_retry_upserts_same_chunks_without_duplicates(self):
        pending = [
            self.search_entry(self.travel_v2),
            self.search_entry(self.travel_v2_extra),
        ]

        self.assertEqual(
            await self.writer.upsert_pending(self.attempt(1), self.g1, pending, self.tx), 2
        )
        after_first_write = self.stored_sources()
        self.assertCountEqual(
            after_first_write,
            [self.travel_v1, self.travel_v2, self.travel_v2_extra, self.transport],
        )

        self.assertEqual(
            await self.writer.upsert_pending(self.attempt(2), self.g1, pending, self.tx), 2
        )
        self.assertCountEqual(self.stored_sources(), after_first_write)
        self.assertCountEqual(
            await self.visible_evidence(),
            [self.expected(self.travel_v1), self.expected(self.transport)],
        )

    async def test_same_chunk_can_exist_in_two_generations_and_only_active_is_visible(self):
        pending = self.search_entry(self.travel_v2)
        attempt = self.attempt(1)
        self.assertEqual(await self.writer.upsert_pending(attempt, self.g1, [pending], self.tx), 1)
        self.assertEqual(await self.writer.upsert_pending(attempt, self.g2, [pending], self.tx), 1)
        self.assertEqual(self.stored_sources().count(self.travel_v2), 2)
        self.publish_v2()
        self.assertIn(self.expected(self.travel_v2), await self.visible_evidence())

        ref = VersionRef.model_validate(pending.ref.model_dump(exclude={"chunk_id"}))
        self.assertEqual(await self.writer.delete_version(ref, self.tx, self.g1), 1)
        self.assertEqual(self.stored_sources().count(self.travel_v2), 1)
        self.assertNotIn(self.expected(self.travel_v2), await self.visible_evidence())

    async def test_cleaning_old_version_preserves_new_and_unrelated_entries(self):
        other_workspace_v1 = self.travel_v1._replace(workspace_id=UUID(int=4))
        other_entry = self.search_entry(self.travel_v1).model_copy(
            update={"ref": SourceRef(**other_workspace_v1._asdict())}
        )
        self.connection.execute(self.entries.insert(), [self.index_row(other_entry)])
        await self.writer.upsert_pending(
            self.attempt(1), self.g1, [self.search_entry(self.travel_v2)], self.tx
        )
        self.publish_v2()

        old_version = VersionRef(
            workspace_id=self.travel_v1.workspace_id,
            kb_id=self.travel_v1.kb_id,
            document_id=self.travel_v1.document_id,
            version_id=self.travel_v1.version_id,
        )
        self.assertEqual(await self.writer.delete_version(old_version, self.tx), 1)
        self.assertEqual(await self.writer.delete_version(old_version, self.tx), 0)
        self.assertCountEqual(
            self.stored_sources(), [self.travel_v2, self.transport, other_workspace_v1]
        )
        self.assertCountEqual(
            await self.visible_evidence(),
            [self.expected(self.travel_v2), self.expected(self.transport)],
        )

    async def test_failed_v2_write_preserves_active_v1_and_rolls_back_partial_index(
        self,
    ):
        pending = [
            self.search_entry(self.travel_v2),
            self.search_entry(self.travel_v2_extra),
        ]
        original_index = self.stored_sources()

        # 第二个切片仅在同批第一个已插入时失败，确保覆盖部分写入的回滚。
        self.connection.exec_driver_sql(f"""
            CREATE TRIGGER fail_second_v2_chunk
            BEFORE INSERT ON search_entries
            WHEN NEW.chunk_id = '{self.travel_v2_extra.chunk_id.hex}'
                 AND EXISTS (
                    SELECT 1 FROM search_entries
                    WHERE workspace_id = NEW.workspace_id
                      AND version_id = NEW.version_id
                      AND embedding_config_id = NEW.embedding_config_id
                      AND chunk_id = '{self.travel_v2.chunk_id.hex}'
                 )
            BEGIN
                SELECT RAISE(ABORT, 'simulated second chunk write failure');
            END
        """)

        attempt = self.attempt(1)
        # Fake 模拟 B 在同一事务内先写双索引，成功后才发布。
        with (
            self.assertRaisesRegex(IntegrityError, "simulated second chunk write failure"),
            self.connection.begin_nested(),
        ):
            await self.writer.upsert_pending(attempt, self.g1, pending, self.tx)
            self.publish_v2()

        self.check_attempt.assert_awaited_once_with(attempt, pending[0], self.tx)
        self.assertCountEqual(self.stored_sources(), original_index)
        active_version_id = self.connection.execute(
            select(self.documents.c.active_version_id).where(
                self.documents.c.workspace_id == self.workspace_id,
                self.documents.c.kb_id == self.kb_id,
                self.documents.c.document_id == self.travel_v1.document_id,
            )
        ).scalar_one()
        self.assertEqual(active_version_id, self.travel_v1.version_id)
        self.assertCountEqual(
            await self.visible_evidence(),
            [self.expected(self.travel_v1), self.expected(self.transport)],
        )
