"""验证独立检索的查询过滤、证据范围和配置绑定。"""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Uuid, column, create_engine, select, table
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.retrieval.adapters.retrieval import PostgresRecall
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.repository import scoped_entries
from pyknora.modules.retrieval.service import Excerpt, RetrievalService


def uid(value: int) -> UUID:
    return UUID(int=value)


WORKSPACE, OTHER_WORKSPACE = uid(1), uid(2)
KB, UNGRANTED_KB = uid(3), uid(4)
CONFIG, OLD_CONFIG = uid(5), uid(6)
SOURCE = SourceKey(WORKSPACE, KB, uid(10), uid(11), uid(12))
SECOND = SourceKey(WORKSPACE, KB, uid(20), uid(21), uid(22))
OLD = SOURCE._replace(version_id=uid(13), chunk_id=uid(14))
PENDING = SOURCE._replace(version_id=uid(15), chunk_id=uid(16))
OTHER = SOURCE._replace(workspace_id=OTHER_WORKSPACE)
UNGRANTED = SOURCE._replace(kb_id=UNGRANTED_KB)
VERSION_FIELDS = SourceKey._fields[:-1]
ACTIVE = table("active_versions", *(column(field, Uuid()) for field in VERSION_FIELDS))


def batch(config_id=CONFIG, dimension=3):
    return EmbeddingBatch(
        model_config_id=config_id, dimension=dimension, vectors=[[1.0] * dimension]
    )


def scope(kbs=(KB,), action="READ"):
    return SimpleNamespace(
        scope=SimpleNamespace(
            context=SimpleNamespace(workspace_id=WORKSPACE), kb_ids=kbs, action=action
        )
    )


class ScopeSqlTests(TestCase):
    def test_filter_runs_on_rows_before_ranking(self):
        with create_engine("sqlite://").begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE search_entries (workspace_id, kb_id, document_id, "
                "version_id, chunk_id, generation_id, embedding_config_id, dimension, embedding, "
                "keyword_terms)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE active_versions (workspace_id, kb_id, document_id, version_id)"
            )
            IndexGeneration.__table__.create(connection)
            candidates = [
                (SOURCE, CONFIG, 3),
                (SECOND, CONFIG, 3),
                (OLD, CONFIG, 3),
                (PENDING, CONFIG, 3),
                (OTHER, CONFIG, 3),
                (UNGRANTED, CONFIG, 3),
                (SOURCE, OLD_CONFIG, 3),
                (SOURCE, CONFIG, 2),
                (SOURCE._replace(document_id=uid(99)), CONFIG, 3),
            ]
            connection.exec_driver_sql(
                "INSERT INTO search_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (*[item.hex for item in source], None, cfg.hex, dim, "[]", "差旅")
                    for source, cfg, dim in candidates
                ],
            )
            connection.exec_driver_sql(
                "INSERT INTO active_versions VALUES (?, ?, ?, ?)",
                [
                    tuple(item.hex for item in source[:-1])
                    for source in (SOURCE, SECOND, OTHER, UNGRANTED, SOURCE)
                ],
            )

            def results(workspace, kbs, query_batch):
                query = scoped_entries(workspace, kbs, select(ACTIVE), query_batch)
                return connection.execute(query).all()

            self.assertCountEqual(
                [row.chunk_id for row in results(WORKSPACE, (KB,), batch())],
                [SOURCE.chunk_id, SECOND.chunk_id],
            )
            self.assertEqual(len(results(WORKSPACE, (KB,), batch(OLD_CONFIG))), 1)
            self.assertEqual(results(WORKSPACE, (), batch()), [])
            self.assertEqual(results(WORKSPACE, (KB,), batch(dimension=4)), [])


class RetrievalTests(IsolatedAsyncioTestCase):
    async def test_compiles_both_postgres_routes_in_one_query(self):
        connection = AsyncMock()
        result = Mock()
        result.mappings.return_value = [{**SOURCE._asdict(), "route": "vector", "score": 0.9}]
        connection.execute.return_value = result
        current = AsyncMock(return_value=select(ACTIVE))
        recall = PostgresRecall(connection, current, tokenize=str.split)

        result = await recall(scope(), "差旅 住宿", batch())
        self.assertEqual(result, [IndexHit(SOURCE, "vector", 0.9)])
        current.assert_awaited_once()
        connection.execute.assert_awaited_once()
        statement, inputs = connection.execute.await_args.args
        compiled = statement.compile(dialect=PGDialect_asyncpg())
        sql = str(compiled)
        self.assertIn(" AS MATERIALIZED ", sql)
        self.assertIn("<=>", sql)
        self.assertIn("@@", sql)
        self.assertIn("UNION ALL", sql)
        self.assertEqual(sql.count("search_entries.embedding_config_id ="), 2)
        self.assertEqual(sql.count("search_entries.dimension ="), 2)
        self.assertEqual(sql.count("WHERE search_entries.workspace_id ="), 2)
        self.assertEqual(sql.count("EXISTS"), 2)
        self.assertEqual(sql.count("IS NOT DISTINCT FROM"), 2)
        self.assertEqual(set(inputs), {"query_vector", "keyword_query"})
        self.assertEqual(inputs["keyword_query"], "差旅 住宿")
        self.assertEqual(set(inputs) - set(compiled.positiontup), set())

    async def test_fuses_both_routes_and_rechecks_source_before_returning_evidence(
        self,
    ):
        embed_query = AsyncMock(return_value=batch())
        recall = AsyncMock(
            return_value=[
                IndexHit(SOURCE, "vector", 0.7),
                IndexHit(SECOND, "vector", 0.8),
                IndexHit(SOURCE, "keyword", 0.4),
                IndexHit(SOURCE, "keyword", 0.3),
                IndexHit(OLD, "keyword", 1.0),
                IndexHit(OTHER, "vector", 0.99),
                IndexHit(UNGRANTED, "keyword", 0.99),
            ]
        )

        async def read(_, source):
            if source == OLD:
                return None
            title = "差旅" if source == SOURCE else "交通"
            return Excerpt(
                source,
                title,
                title,
                SourceLocator(kind="SECTION", section_path=[title]),
            )

        read_excerpt = AsyncMock(side_effect=read)
        service = RetrievalService(embed_query, recall, read_excerpt)
        allowed, budget = scope(), object()
        evidence = await service.hybrid_search(allowed, "  差旅  ", budget)

        self.assertEqual(
            [item.ref.chunk_id for item in evidence], [SOURCE.chunk_id, SECOND.chunk_id]
        )
        self.assertEqual([item.rank for item in evidence], [1, 2])
        self.assertEqual(evidence[0].locator.section_path, ["差旅"])
        embed_query.assert_awaited_once_with(allowed, "差旅", budget)
        self.assertEqual(
            {call.args[1] for call in read_excerpt.await_args_list},
            {SOURCE, SECOND, OLD},
        )

    async def test_missing_read_scope_skips_all_dependencies(self):
        embed_query, recall, read_excerpt = AsyncMock(), AsyncMock(), AsyncMock()
        service = RetrievalService(embed_query, recall, read_excerpt)

        self.assertEqual(await service.hybrid_search(scope(kbs=()), "差旅", object()), [])
        self.assertEqual(await service.hybrid_search(scope(action="WRITE"), "差旅", object()), [])
        self.assertEqual(await service.hybrid_search(scope(), "  ", object()), [])
        for dependency in (embed_query, recall, read_excerpt):
            dependency.assert_not_awaited()

    async def test_rejects_batch_without_one_query_vector(self):
        value = batch().model_copy(update={"vectors": []})
        recall, reader = AsyncMock(), AsyncMock()
        service = RetrievalService(AsyncMock(return_value=value), recall, reader)
        with self.assertRaisesRegex(ValueError, "一个问题向量"):
            await service.hybrid_search(scope(), "差旅", object())
        recall.assert_not_awaited()

    def test_evidence_score_and_rank_reject_coerced_numeric_types(self):
        payload = {
            "ref": SourceRef(**SOURCE._asdict()),
            "text": "差旅",
            "title": "制度",
            "locator": {"kind": "TEXT_LINES", "line_start": 1, "line_end": 1},
            "score": 0.5,
            "rank": 1,
        }
        for field, value in (
            ("score", "0.5"),
            ("score", True),
            ("rank", "1"),
            ("rank", True),
        ):
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(ValidationError),
            ):
                Evidence.model_validate({**payload, field: value})

    def test_evidence_locator_requires_fields_for_source_kind(self):
        payload = {
            "ref": SourceRef(**SOURCE._asdict()),
            "text": "差旅",
            "title": "制度",
            "score": 0.5,
            "rank": 1,
        }
        for kind in ("PDF_PAGE", "SECTION", "TEXT_LINES", "WEB_SECTION"):
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                Evidence.model_validate({**payload, "locator": {"kind": kind}})
