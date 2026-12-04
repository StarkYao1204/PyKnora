"""工作区检索参数的持久化读写（迁移 0311 / 0402）。

查询期参数保存即生效；索引期参数保存后标记 ``rebuild_required``，
需要重建候选代次并激活后才生效。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import AuditOutcome, GenerationStatus, Role
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.retrieval import (
    IndexBuildSettings,
    RetrievalQuerySettings,
    RetrievalSettingsView,
)
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.retrieval.models import IndexGeneration, WorkspaceRetrievalSetting
from pyknora.shared.web.errors import forbidden


def _row_to_view(
    row: WorkspaceRetrievalSetting | None, defaults: RetrievalQuerySettings
) -> RetrievalSettingsView:
    if row is None:
        return RetrievalSettingsView(query=defaults)
    query = RetrievalQuerySettings(
        top_k=row.top_k,
        candidate_pool=row.candidate_pool,
        rrf_k=row.rrf_k,
        vector_weight=row.vector_weight,
        keyword_weight=row.keyword_weight,
        min_score=row.min_score,
        rrf_min_score=row.rrf_min_score,
        rerank_enabled=row.rerank_enabled,
        rerank_top_n=row.rerank_top_n,
        rerank_relative_floor=row.rerank_relative_floor,
        default_mode=row.default_mode,
        query_rewrite_enabled=row.query_rewrite_enabled,
    )
    index = IndexBuildSettings(
        chunk_size=row.index_chunk_size,
        chunk_overlap=row.index_chunk_overlap,
        max_chars=row.index_max_chars,
        preprocessing_version=row.preprocessing_version,
        embedding_config_id=row.embedding_config_id,
    )
    return RetrievalSettingsView(query=query, index=index, updated_at=row.updated_at)


class RetrievalSettingsService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        *,
        defaults: RetrievalQuerySettings | None = None,
        audit: AuditPort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._defaults = defaults or RetrievalQuerySettings()
        self._audit = audit

    async def _active_fingerprint(self, db: AsyncSession, workspace_id: uuid.UUID) -> dict | None:
        """取工作区内任一 ACTIVE 代次指纹；用于计算是否需要重建。"""
        row = (
            (
                await db.execute(
                    select(IndexGeneration.config_fingerprint).where(
                        IndexGeneration.workspace_id == workspace_id,
                        IndexGeneration.status == GenerationStatus.ACTIVE,
                    )
                )
            )
            .scalars()
            .first()
        )
        return row if isinstance(row, dict) else None

    async def _rebuild_required(
        self, db: AsyncSession, workspace_id: uuid.UUID, index: IndexBuildSettings
    ) -> bool:
        fingerprint = await self._active_fingerprint(db, workspace_id)
        if fingerprint is None:
            return False
        return any(
            (
                int(fingerprint.get("chunk_size", 0)) != index.chunk_size,
                int(fingerprint.get("chunk_overlap", 0)) != index.chunk_overlap,
                int(fingerprint.get("chunk_max_chars", 0)) != index.max_chars,
                str(fingerprint.get("preprocessing_version", "")) != index.preprocessing_version,
                index.embedding_config_id is not None
                and str(fingerprint.get("embedding_config_id")) != str(index.embedding_config_id),
            )
        )

    async def get(self, workspace_id: uuid.UUID) -> RetrievalSettingsView:
        async with self._session_factory() as db:
            row = await db.get(WorkspaceRetrievalSetting, workspace_id)
            view = _row_to_view(row, self._defaults)
            if row is not None:
                view.rebuild_required = await self._rebuild_required(db, workspace_id, view.index)
            return view

    async def set(self, ctx: AuthContext, settings: RetrievalSettingsView) -> RetrievalSettingsView:
        if ctx.role != Role.WORKSPACE_ADMIN:
            raise forbidden()
        now = datetime.now(UTC)
        async with self._session_factory() as db:
            row = await db.get(WorkspaceRetrievalSetting, ctx.workspace_id)
            query = settings.query
            index = settings.index
            if row is None:
                row = WorkspaceRetrievalSetting(
                    workspace_id=ctx.workspace_id,
                    **query.model_dump(),
                    index_chunk_size=index.chunk_size,
                    index_chunk_overlap=index.chunk_overlap,
                    index_max_chars=index.max_chars,
                    preprocessing_version=index.preprocessing_version,
                    embedding_config_id=index.embedding_config_id,
                    updated_by=ctx.actor_id,
                    updated_at=now,
                )
                db.add(row)
            else:
                for field, value in query.model_dump().items():
                    setattr(row, field, value)
                row.index_chunk_size = index.chunk_size
                row.index_chunk_overlap = index.chunk_overlap
                row.index_max_chars = index.max_chars
                row.preprocessing_version = index.preprocessing_version
                row.embedding_config_id = index.embedding_config_id
                row.updated_by = ctx.actor_id
                row.updated_at = now
            await db.flush()
            view = _row_to_view(row, self._defaults)
            view.rebuild_required = await self._rebuild_required(db, ctx.workspace_id, index)
            await db.commit()
        if self._audit is not None:
            try:
                await self._audit.record(
                    ctx,
                    "RETRIEVAL_SETTINGS_UPDATED",
                    AuditOutcome.SUCCESS,
                    target_type="RETRIEVAL_SETTINGS",
                    target_id=ctx.workspace_id,
                )
            except Exception:  # noqa: BLE001 - 审计是旁路
                pass
        return view
