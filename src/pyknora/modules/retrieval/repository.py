"""构造同一查询快照内的授权双路召回。"""

import json
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import (
    Integer,
    Text,
    Uuid,
    any_,
    bindparam,
    column,
    exists,
    func,
    insert,
    select,
    table,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Select

from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.knowledge import SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint, GenerationRef
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.keyword import keyword_candidates
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.vector import vector_candidates

_ENTRIES = table(
    "search_entries",
    *(column(field, Uuid()) for field in SourceKey._fields),
    column("generation_id", Uuid()),
    column("embedding_config_id", Uuid()),
    column("dimension", Integer()),
    column("embedding", Text()),
    column("keyword_terms", Text()),
)
_VERSION_FIELDS = SourceKey._fields[:-1]


async def initialize_g1(
    connection: AsyncConnection, ref: GenerationRef, fingerprint: ConfigFingerprint
) -> int:
    """初始化首个生效代次并领用可兼容的旧索引，提交由调用方管理。"""
    fingerprint_data = fingerprint.model_dump(mode="json")
    generation_scope = (
        IndexGeneration.workspace_id == ref.workspace_id,
        IndexGeneration.kb_id == ref.kb_id,
    )
    legacy_scope = (
        _ENTRIES.c.workspace_id == ref.workspace_id,
        _ENTRIES.c.kb_id == ref.kb_id,
        _ENTRIES.c.generation_id.is_(None),
    )
    matching_config = _ENTRIES.c.embedding_config_id == fingerprint.embedding_config_id

    async with connection.begin_nested():
        current = (
            await connection.execute(
                select(IndexGeneration.id, IndexGeneration.config_fingerprint)
                .where(*generation_scope, IndexGeneration.status == GenerationStatus.ACTIVE)
                .with_for_update()
            )
        ).one_or_none()
        if current is not None:
            if current.id == ref.generation_id and current.config_fingerprint == fingerprint_data:
                return 0
            raise ValueError("知识库已有不同的生效代次，不能重新初始化 G1")

        if await connection.scalar(select(exists().where(*generation_scope))):
            raise ValueError("知识库已有索引代次，应走代次切换流程")
        if await connection.scalar(select(exists().where(*legacy_scope, ~matching_config))):
            raise ValueError("旧索引的 Embedding 配置与 G1 指纹不一致，需要先确认如何重建")

        await connection.execute(
            insert(IndexGeneration).values(
                id=ref.generation_id,
                workspace_id=ref.workspace_id,
                kb_id=ref.kb_id,
                config_fingerprint=fingerprint_data,
                fingerprint_sha256=fingerprint.fingerprint_sha256,
                status=GenerationStatus.ACTIVE,
                activated_at=func.now(),
            )
        )
        adopted = await connection.execute(
            update(_ENTRIES)
            .where(*legacy_scope, matching_config)
            .values(generation_id=ref.generation_id)
        )
        return adopted.rowcount


def scoped_entries(
    workspace_id: UUID,
    kb_ids: Sequence[UUID],
    active_versions: Select,
    batch: EmbeddingBatch,
    *,
    validation_generation_id: UUID | None = None,
) -> Select:
    """限制授权范围、当前文档版本、索引代次、配置与维度。"""
    active = active_versions.subquery("active_versions")
    is_active = (
        select(1)
        .select_from(active)
        .where(*(active.c[field] == _ENTRIES.c[field] for field in _VERSION_FIELDS))
        .correlate(_ENTRIES)
        .exists()
    )
    if validation_generation_id is not None:
        generation_filter = _ENTRIES.c.generation_id == validation_generation_id
    else:
        active_generation = (
            select(IndexGeneration.id)
            .where(
                IndexGeneration.workspace_id == _ENTRIES.c.workspace_id,
                IndexGeneration.kb_id == _ENTRIES.c.kb_id,
                IndexGeneration.status == GenerationStatus.ACTIVE,
            )
            .correlate(_ENTRIES)
            .scalar_subquery()
        )
        # 没有生效代次的库仍可读迁移前的索引。G1 生效后，仅允许读取该代次。
        generation_filter = _ENTRIES.c.generation_id.is_not_distinct_from(active_generation)
    return select(_ENTRIES).where(
        _ENTRIES.c.workspace_id == workspace_id,
        _ENTRIES.c.kb_id.in_(kb_ids),
        _ENTRIES.c.embedding_config_id == batch.model_config_id,
        _ENTRIES.c.dimension == batch.dimension,
        is_active,
        generation_filter,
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
    validation_generation_id: UUID | None = None,
) -> list[IndexHit]:
    scoped = scoped_entries(
        workspace_id,
        kb_ids,
        active_versions,
        batch,
        validation_generation_id=validation_generation_id,
    )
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


async def generation_sources(connection: AsyncConnection, generation_id: UUID) -> list[SourceRef]:
    """用于校验时检查目标代次的所有引用，范围异常的行也会被计入。"""
    result = await connection.execute(
        select(*(_ENTRIES.c[field] for field in SourceKey._fields)).where(
            _ENTRIES.c.generation_id == generation_id
        )
    )
    return [SourceRef.model_validate(row) for row in result.mappings()]


def candidate_versions(ref: GenerationRef, active_version_ids: frozenset[UUID]) -> Select:
    """使用 B 提供的生效版本集合限定候选代次的检索。"""
    entries = _ENTRIES.alias("candidate_entries")
    versions = bindparam("candidate_version_ids", sorted(active_version_ids), type_=ARRAY(Uuid()))
    return (
        select(*(entries.c[field] for field in _VERSION_FIELDS))
        .where(
            entries.c.workspace_id == ref.workspace_id,
            entries.c.kb_id == ref.kb_id,
            entries.c.generation_id == ref.generation_id,
            entries.c.version_id == any_(versions),
        )
        .distinct()
    )


async def generation_entries(
    connection: AsyncConnection, generation_id: UUID, version_ids: frozenset[UUID]
) -> list:
    """读取代次内、仍处于生效版本的索引条目，供 G2 校验构造样本。"""
    result = await connection.execute(
        select(_ENTRIES).where(
            _ENTRIES.c.generation_id == generation_id,
            _ENTRIES.c.version_id.in_(sorted(version_ids)),
        )
    )
    return list(result.mappings())
