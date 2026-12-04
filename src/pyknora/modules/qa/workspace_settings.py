"""问答侧读取工作区检索参数。

按模块独立原则，不 import retrieval 实现；只读取其持久化表的列名，未落库
时回落到全局默认值。
"""

from __future__ import annotations

import uuid

from sqlalchemy import Float, Integer, Uuid, column, select, table
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

_SETTINGS = table(
    "retrieval_settings",
    column("workspace_id", Uuid),
    column("top_k", Integer),
    column("min_score", Float),
    column("rrf_min_score", Float),
)


async def read_workspace_settings(
    session_factory: sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    *,
    default_top_k: int,
    default_min_score: float,
    default_rrf_min_score: float = 0.0,
) -> tuple[int, float, float]:
    async with session_factory() as db:
        row = (
            await db.execute(
                select(
                    _SETTINGS.c.top_k,
                    _SETTINGS.c.min_score,
                    _SETTINGS.c.rrf_min_score,
                ).where(_SETTINGS.c.workspace_id == workspace_id)
            )
        ).one_or_none()
    if row is None:
        return default_top_k, default_min_score, default_rrf_min_score
    return int(row[0]), float(row[1]), float(row[2])
