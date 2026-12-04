"""问答侧读取工作区查询期参数，未落库时回落默认值。"""

from __future__ import annotations

import uuid
from unittest import IsolatedAsyncioTestCase

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.contracts.retrieval import RetrievalQuerySettings
from pyknora.modules.qa.workspace_settings import _SETTINGS, read_workspace_settings
from pyknora.modules.retrieval.models import WorkspaceRetrievalSetting


class WorkspaceSettingsTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        async with self.engine.begin() as connection:
            await connection.run_sync(WorkspaceRetrievalSetting.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.workspace = uuid.uuid4()
        self.defaults = RetrievalQuerySettings(top_k=10, min_score=0.2)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_defaults(self) -> None:
        value = await read_workspace_settings(
            self.session_factory, self.workspace, defaults=self.defaults
        )
        self.assertEqual(value.top_k, 10)
        self.assertEqual(value.min_score, 0.2)
        self.assertEqual(value.rrf_min_score, 0.0)

    async def test_persisted_values(self) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(_SETTINGS).values(
                    workspace_id=self.workspace,
                    top_k=4,
                    min_score=0.6,
                    rrf_min_score=0.01,
                    candidate_pool=40,
                    rrf_k=50,
                    vector_weight=2.0,
                    keyword_weight=0.5,
                    rerank_enabled=False,
                    rerank_top_n=10,
                    rerank_relative_floor=0.1,
                    default_mode="vector",
                    query_rewrite_enabled=True,
                )
            )
        value = await read_workspace_settings(
            self.session_factory, self.workspace, defaults=self.defaults
        )
        self.assertEqual(value.top_k, 4)
        self.assertEqual(value.min_score, 0.6)
        self.assertEqual(value.candidate_pool, 40)
        self.assertFalse(value.rerank_enabled)
        self.assertEqual(value.default_mode, "vector")
        self.assertTrue(value.query_rewrite_enabled)
