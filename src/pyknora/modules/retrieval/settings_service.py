"""工作区检索参数的持久化读写（迁移 0311）。

模块内自持服务：装配层（共享文件）不在本 PR 修改，路由直接用容器提供的
session_factory 构造本服务。未落库的工作区回落到 Settings 全局默认值。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.modules.retrieval.models import WorkspaceRetrievalSetting
from pyknora.shared.web.errors import invalid_request


class RetrievalSettingsService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        *,
        default_top_k: int,
        default_min_score: float,
        default_rrf_min_score: float = 0.0,
    ) -> None:
        self._session_factory = session_factory
        self._default_top_k = default_top_k
        self._default_min_score = default_min_score
        self._default_rrf_min_score = default_rrf_min_score

    async def get(self, workspace_id: uuid.UUID) -> tuple[int, float, float]:
        async with self._session_factory() as db:
            row = await db.get(WorkspaceRetrievalSetting, workspace_id)
        if row is None:
            return self._default_top_k, self._default_min_score, self._default_rrf_min_score
        return row.top_k, row.min_score, row.rrf_min_score

    async def set(
        self,
        workspace_id: uuid.UUID,
        *,
        top_k: int,
        min_score: float,
        rrf_min_score: float,
    ) -> tuple[int, float, float]:
        if not 1 <= top_k <= 50:
            raise invalid_request("top_k 必须在 1 到 50 之间。")
        if not 0.0 <= min_score <= 1.0:
            raise invalid_request("min_score 必须在 0 到 1 之间。")
        if not 0.0 <= rrf_min_score <= 1.0:
            raise invalid_request("rrf_min_score 必须在 0 到 1 之间。")
        async with self._session_factory() as db:
            row = await db.get(WorkspaceRetrievalSetting, workspace_id)
            if row is None:
                db.add(
                    WorkspaceRetrievalSetting(
                        workspace_id=workspace_id,
                        top_k=top_k,
                        min_score=min_score,
                        rrf_min_score=rrf_min_score,
                        updated_at=datetime.now(UTC),
                    )
                )
            else:
                row.top_k = top_k
                row.min_score = min_score
                row.rrf_min_score = rrf_min_score
                row.updated_at = datetime.now(UTC)
            await db.commit()
        return top_k, min_score, rrf_min_score
