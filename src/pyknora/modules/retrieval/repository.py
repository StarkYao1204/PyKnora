"""构造同一查询快照内的授权双路召回。"""

import json
from collections.abc import Sequence
from typing import Any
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
    text,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Select

from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.errors import DomainError, ErrorCode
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


async def ensure_active_generation(
    connection: AsyncConnection, ref: GenerationRef, fingerprint: ConfigFingerprint
) -> UUID:
    """保证知识库有生效代次：已有则返回；没有则原子创建 G1 并领养配置一致的旧索引。

    与 ``initialize_g1`` 的区别：这里是「首次上传时的自动初始化」，允许被并发调用。
    后到的事务会在「每库唯一生效代次」的部分唯一索引上等待，随后 ``ON CONFLICT DO NOTHING``
    让它直接读到先到者创建的代次，而不是报唯一约束冲突。

    Raises:
        DomainError: ``MODEL_MIGRATION_REQUIRED``——生效代次用的是另一个 Embedding 配置；
            ``INVALID_STATE``——有代次却没有生效的，或旧索引与当前配置不一致。
    """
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

    def active_row():
        return select(IndexGeneration.id, IndexGeneration.config_fingerprint).where(
            *generation_scope, IndexGeneration.status == GenerationStatus.ACTIVE
        )

    def use_existing(row: Any) -> UUID:
        """已有生效代次：它的 Embedding 配置必须与当前配置一致，否则提示先做索引迁移。"""
        if row.config_fingerprint.get("embedding_config_id") != str(
            fingerprint.embedding_config_id
        ):
            raise DomainError(
                ErrorCode.MODEL_MIGRATION_REQUIRED,
                "知识库的生效索引使用的是另一个 Embedding 配置：请把 Embedding 配置切回原样，"
                "或完成索引迁移后再上传。",
            )
        return row.id

    current = (await connection.execute(active_row())).one_or_none()
    if current is not None:
        return use_existing(current)
    if await connection.scalar(select(exists().where(*generation_scope))):
        # 有代次却没有生效的。并发下也可能是别人刚建好、而上面那次读取早于它的提交：
        # 用一条新语句重读（新快照），读得到就直接用，避免误报。
        winner = (await connection.execute(active_row())).one_or_none()
        if winner is None:
            raise DomainError(
                ErrorCode.INVALID_STATE,
                "知识库存在索引代次但没有生效代次，请通过校验与激活流程恢复。",
            )
        return use_existing(winner)
    if await connection.scalar(select(exists().where(*legacy_scope, ~matching_config))):
        raise DomainError(
            ErrorCode.INVALID_STATE,
            "知识库里旧索引的 Embedding 配置与当前配置不一致，需要先重建索引。",
        )

    values = {
        "id": ref.generation_id,
        "workspace_id": ref.workspace_id,
        "kb_id": ref.kb_id,
        "config_fingerprint": fingerprint_data,
        "fingerprint_sha256": fingerprint.fingerprint_sha256,
        "status": GenerationStatus.ACTIVE,
        # 回滚只接受「曾经生效」的代次，所以创建时就要写入生效时间。
        "activated_at": func.now(),
    }
    dialect = connection.dialect.name
    statement = (
        postgresql_insert(IndexGeneration)
        if dialect == "postgresql"
        else sqlite_insert(IndexGeneration)
    ).values(**values)
    inserted = await connection.execute(
        statement.on_conflict_do_nothing(
            index_elements=["workspace_id", "kb_id"], index_where=text("status = 'ACTIVE'")
        ).returning(IndexGeneration.id)
    )
    winner = inserted.scalar_one_or_none()
    if winner is None:
        # 并发下别人先建好（本语句在唯一索引上等到对方提交后落空）：读它的，不重复创建。
        row = (await connection.execute(active_row())).one_or_none()
        if row is None:
            raise DomainError(ErrorCode.INVALID_STATE, "无法确定知识库的生效索引代次。")
        return use_existing(row)
    await connection.execute(
        update(_ENTRIES)
        .where(*legacy_scope, matching_config)
        .values(generation_id=ref.generation_id)
    )
    return winner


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


async def indexed_chunk_ids(
    connection: AsyncConnection, workspace_id: UUID, kb_id: UUID
) -> set[UUID]:
    """知识库当前生效代次实际索引着的切片 ID。

    代次退役后旧切片正文仍保留（旧引用要能读到），所以「文档的生效版本有哪些切片」
    会把历史代次的切片也算进去。换 Embedding 配置时用它约束待重嵌入的范围，
    避免把旧代次的切片重复写进候选代次。
    """
    active = (
        (
            await connection.execute(
                select(IndexGeneration.id).where(
                    IndexGeneration.workspace_id == workspace_id,
                    IndexGeneration.kb_id == kb_id,
                    IndexGeneration.status == GenerationStatus.ACTIVE,
                )
            )
        )
        .scalars()
        .one_or_none()
    )
    if active is None:
        return set()
    chunk_ids = await connection.scalars(
        select(_ENTRIES.c.chunk_id).where(
            _ENTRIES.c.workspace_id == workspace_id,
            _ENTRIES.c.kb_id == kb_id,
            _ENTRIES.c.generation_id == active,
        )
    )
    return set(chunk_ids.all())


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
