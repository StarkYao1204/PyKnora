"""问答侧读取工作区检索参数。

按模块独立原则，不 import retrieval 实现；只读取其持久化表的列名，未落库
时回落到全局默认值。
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, Float, Integer, String, Uuid, column, select, table
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.retrieval import RetrievalQuerySettings

_SETTINGS = table(
    "retrieval_settings",
    column("workspace_id", Uuid),
    column("top_k", Integer),
    column("min_score", Float),
    column("rrf_min_score", Float),
    column("candidate_pool", Integer),
    column("rrf_k", Integer),
    column("vector_weight", Float),
    column("keyword_weight", Float),
    column("rerank_enabled", Boolean),
    column("rerank_top_n", Integer),
    column("rerank_relative_floor", Float),
    column("default_mode", String),
    column("query_rewrite_enabled", Boolean),
)


async def read_workspace_settings(
    session_factory: sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    *,
    defaults: RetrievalQuerySettings,
) -> RetrievalQuerySettings:
    """读取工作区查询期参数；未落库时返回全局默认值。"""
    async with session_factory() as db:
        row = (
            await db.execute(select(*_SETTINGS.c).where(_SETTINGS.c.workspace_id == workspace_id))
        ).one_or_none()
    if row is None:
        return defaults
    return RetrievalQuerySettings(
        top_k=int(row.top_k),
        candidate_pool=int(row.candidate_pool),
        rrf_k=int(row.rrf_k),
        vector_weight=float(row.vector_weight),
        keyword_weight=float(row.keyword_weight),
        min_score=float(row.min_score),
        rrf_min_score=float(row.rrf_min_score),
        rerank_enabled=bool(row.rerank_enabled),
        rerank_top_n=int(row.rerank_top_n),
        rerank_relative_floor=float(row.rerank_relative_floor),
        default_mode=str(row.default_mode),
        query_rewrite_enabled=bool(row.query_rewrite_enabled),
    )
