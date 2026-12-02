"""构造同一查询快照内的授权双路召回。"""

import json
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Integer, Text, Uuid, column, select, table, union_all
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Select

from pyknora.contracts.models import EmbeddingBatch
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.keyword import keyword_candidates
from pyknora.modules.retrieval.vector import vector_candidates

_ENTRIES = table(
    "search_entries",
    *(column(field, Uuid()) for field in SourceKey._fields),
    column("embedding_config_id", Uuid()),
    column("dimension", Integer()),
    column("embedding", Text()),
    column("keyword_terms", Text()),
)
_VERSION_FIELDS = SourceKey._fields[:-1]


def scoped_entries(
    workspace_id: UUID,
    kb_ids: Sequence[UUID],
    active_versions: Select,
    batch: EmbeddingBatch,
) -> Select:
    """限制授权范围、当前活动版本、配置与维度。"""
    active = active_versions.subquery("active_versions")
    is_active = (
        select(1)
        .select_from(active)
        .where(*(active.c[field] == _ENTRIES.c[field] for field in _VERSION_FIELDS))
        .correlate(_ENTRIES)
        .exists()
    )
    return select(_ENTRIES).where(
        _ENTRIES.c.workspace_id == workspace_id,
        _ENTRIES.c.kb_id.in_(kb_ids),
        _ENTRIES.c.embedding_config_id == batch.model_config_id,
        _ENTRIES.c.dimension == batch.dimension,
        is_active,
    )


async def search_index(
    connection: AsyncConnection,
    *,
    workspace_id: UUID,
    kb_ids: Sequence[UUID],
    active_versions: Select,
    batch: EmbeddingBatch,
    keyword_tokens: Sequence[str],
    limit: int,
) -> list[IndexHit]:
    scoped = scoped_entries(workspace_id, kb_ids, active_versions, batch)
    routes = []
    parameters = {}
    if any(batch.vectors[0]):
        routes.append(vector_candidates(scoped, limit))
        parameters["query_vector"] = json.dumps(batch.vectors[0], allow_nan=False)
    if keyword_tokens:
        routes.append(keyword_candidates(scoped, limit))
        parameters["keyword_query"] = " ".join(keyword_tokens)
    if not routes:
        return []

    # 单条 SQL 保证两路使用相同的文档发布快照和配置。
    branches = [select(route.subquery()) for route in routes]
    result = await connection.execute(union_all(*branches), parameters)
    return [
        IndexHit(
            source=SourceKey(*(row[field] for field in SourceKey._fields)),
            route=row["route"],
            score=row["score"],
        )
        for row in result.mappings()
    ]
