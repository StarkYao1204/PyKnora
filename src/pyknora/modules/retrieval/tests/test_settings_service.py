"""0311：工作区检索参数落库与回落默认值。"""

from __future__ import annotations

import uuid
from unittest import IsolatedAsyncioTestCase

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.modules.retrieval.models import WorkspaceRetrievalSetting
from pyknora.modules.retrieval.settings_service import RetrievalSettingsService
from pyknora.shared.web.errors import DomainError


class RetrievalSettingsServiceTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        async with self.engine.begin() as connection:
            await connection.run_sync(WorkspaceRetrievalSetting.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.service = RetrievalSettingsService(
            self.session_factory, default_top_k=10, default_min_score=0.25
        )
        self.workspace = uuid.uuid4()

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_missing_workspace_falls_back_to_defaults(self) -> None:
        self.assertEqual(await self.service.get(self.workspace), (10, 0.25, 0.0))

    async def test_set_then_get_survives_new_session(self) -> None:
        await self.service.set(self.workspace, top_k=7, min_score=0.4, rrf_min_score=0.02)
        other = RetrievalSettingsService(
            self.session_factory, default_top_k=10, default_min_score=0.25
        )
        self.assertEqual(await other.get(self.workspace), (7, 0.4, 0.02))

    async def test_overwrite_keeps_single_row(self) -> None:
        await self.service.set(self.workspace, top_k=5, min_score=0.1, rrf_min_score=0.0)
        await self.service.set(self.workspace, top_k=3, min_score=0.9, rrf_min_score=0.03)
        self.assertEqual(await self.service.get(self.workspace), (3, 0.9, 0.03))

    async def test_rejects_out_of_range(self) -> None:
        with self.assertRaises(DomainError):
            await self.service.set(self.workspace, top_k=0, min_score=0.1, rrf_min_score=0.0)
        with self.assertRaises(DomainError):
            await self.service.set(self.workspace, top_k=5, min_score=1.2, rrf_min_score=0.0)
        with self.assertRaises(DomainError):
            await self.service.set(self.workspace, top_k=5, min_score=0.1, rrf_min_score=1.5)
