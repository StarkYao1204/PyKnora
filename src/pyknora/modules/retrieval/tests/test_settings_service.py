"""工作区检索参数落库、默认值回落与是否需要重建。"""

from __future__ import annotations

import uuid
from unittest import IsolatedAsyncioTestCase

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.retrieval import (
    IndexBuildSettings,
    RetrievalQuerySettings,
    RetrievalSettingsView,
)
from pyknora.modules.retrieval.models import IndexGeneration, WorkspaceRetrievalSetting
from pyknora.modules.retrieval.settings_service import RetrievalSettingsService
from pyknora.shared.web.errors import DomainError


def _ctx(workspace_id: uuid.UUID, role: Role = Role.WORKSPACE_ADMIN) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=workspace_id,
        role=role,
    )


class RetrievalSettingsServiceTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        async with self.engine.begin() as connection:
            await connection.run_sync(WorkspaceRetrievalSetting.__table__.create)
            await connection.run_sync(IndexGeneration.__table__.create)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.defaults = RetrievalQuerySettings(top_k=10, min_score=0.25)
        self.service = RetrievalSettingsService(self.session_factory, defaults=self.defaults)
        self.workspace = uuid.uuid4()

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_missing_workspace_falls_back_to_defaults(self) -> None:
        view = await self.service.get(self.workspace)
        self.assertEqual(view.query.top_k, 10)
        self.assertEqual(view.query.min_score, 0.25)
        self.assertFalse(view.rebuild_required)

    async def test_set_then_get_survives_new_session(self) -> None:
        body = RetrievalSettingsView(
            query=RetrievalQuerySettings(top_k=7, min_score=0.4, rrf_min_score=0.02),
            index=IndexBuildSettings(chunk_size=300, chunk_overlap=30, max_chars=600),
        )
        await self.service.set(_ctx(self.workspace), body)
        other = RetrievalSettingsService(self.session_factory, defaults=self.defaults)
        view = await other.get(self.workspace)
        self.assertEqual(view.query.top_k, 7)
        self.assertEqual(view.query.min_score, 0.4)
        self.assertEqual(view.query.rrf_min_score, 0.02)
        self.assertEqual(view.index.chunk_size, 300)

    async def test_overwrite_keeps_single_row(self) -> None:
        for top_k in (5, 3):
            await self.service.set(
                _ctx(self.workspace),
                RetrievalSettingsView(query=RetrievalQuerySettings(top_k=top_k)),
            )
        self.assertEqual((await self.service.get(self.workspace)).query.top_k, 3)

    async def test_rejects_out_of_range(self) -> None:
        with self.assertRaises(ValueError):
            RetrievalQuerySettings(top_k=0)
        with self.assertRaises(ValueError):
            RetrievalQuerySettings(min_score=1.2)
        with self.assertRaises(ValueError):
            RetrievalQuerySettings(rrf_min_score=1.5)

    async def test_non_admin_cannot_save(self) -> None:
        with self.assertRaises(DomainError):
            await self.service.set(
                _ctx(self.workspace, Role.USER),
                RetrievalSettingsView(query=RetrievalQuerySettings(top_k=5)),
            )
