"""问答侧读取 0311 持久化参数，未落库时回落默认值。"""

from __future__ import annotations

import uuid
from unittest import IsolatedAsyncioTestCase

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.modules.qa.workspace_settings import _SETTINGS, read_workspace_settings


class WorkspaceSettingsTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        async with self.engine.begin() as connection:
            await connection.exec_driver_sql(
                "CREATE TABLE retrieval_settings ("
                "workspace_id TEXT PRIMARY KEY, top_k INTEGER NOT NULL, "
                "min_score REAL NOT NULL, rrf_min_score REAL NOT NULL DEFAULT 0)"
            )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.workspace = uuid.uuid4()

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_defaults(self) -> None:
        value = await read_workspace_settings(
            self.session_factory,
            self.workspace,
            default_top_k=10,
            default_min_score=0.2,
        )
        self.assertEqual(value, (10, 0.2, 0.0))

    async def test_persisted_values(self) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(_SETTINGS).values(
                    workspace_id=self.workspace, top_k=4, min_score=0.6, rrf_min_score=0.01
                )
            )
        value = await read_workspace_settings(
            self.session_factory,
            self.workspace,
            default_top_k=10,
            default_min_score=0.2,
        )
        self.assertEqual(value, (4, 0.6, 0.01))
