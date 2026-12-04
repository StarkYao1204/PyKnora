"""PostgreSQL 双索引写入，事务由入库调用方管理。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.retrieval import SearchEntry

if TYPE_CHECKING:
    from uuid import UUID

    from pyknora.contracts.knowledge import VersionRef


_UPSERT = text("""
    WITH target_generation AS (
        SELECT id, workspace_id, kb_id, config_fingerprint
        FROM index_generations
        WHERE id = :generation_id AND status IN ('BUILDING', 'ACTIVE')
        FOR SHARE
    ), changed AS (
        INSERT INTO search_entries (
            workspace_id, kb_id, document_id, version_id, chunk_id, generation_id,
            embedding_config_id, dimension, embedding, keyword_tokens, keyword_terms
        )
        SELECT source.workspace_id, source.kb_id, source.document_id, source.version_id,
               source.chunk_id, generation.id, batch.embedding_config_id, batch.dimension,
               CAST(CAST(batch.embedding AS text) AS vector), batch.keyword_tokens,
               to_tsvector('simple', array_to_string(batch.keyword_tokens, ' '))
        FROM jsonb_to_recordset(CAST(:entries AS jsonb)) AS batch(
            ref jsonb, embedding_config_id uuid, dimension integer,
            embedding jsonb, keyword_tokens text[]
        )
        CROSS JOIN LATERAL jsonb_to_record(batch.ref) AS source(
            workspace_id uuid, kb_id uuid, document_id uuid,
            version_id uuid, chunk_id uuid
        )
        JOIN target_generation AS generation
          ON generation.workspace_id = source.workspace_id AND generation.kb_id = source.kb_id
         AND generation.config_fingerprint ->> 'embedding_config_id'
             = CAST(batch.embedding_config_id AS text)
        ON CONFLICT (generation_id, version_id, chunk_id)
        DO UPDATE SET dimension = EXCLUDED.dimension,
                      embedding = EXCLUDED.embedding,
                      keyword_tokens = EXCLUDED.keyword_tokens,
                      keyword_terms = EXCLUDED.keyword_terms
        RETURNING 1
    )
    SELECT count(*) FROM changed
""")

_DELETE = """
    WITH deleted AS (
        DELETE FROM search_entries
        WHERE workspace_id = :workspace_id AND kb_id = :kb_id
          AND document_id = :document_id AND version_id = :version_id{generation_filter}
        RETURNING 1
    )
    SELECT count(*) FROM deleted
"""

# 删除清理（D7）：只回收「目标已软删」的索引条目；分批删，重复执行安全。
_DELETE_DOCUMENT_SCOPE = text("""
    WITH doomed AS (
        SELECT se2.chunk_id FROM search_entries se2
         WHERE se2.workspace_id = :workspace_id AND se2.kb_id = :kb_id
           AND se2.document_id = :document_id
         LIMIT :limit
    ), deleted AS (
        DELETE FROM search_entries se USING doomed
         WHERE se.workspace_id = :workspace_id AND se.kb_id = :kb_id
           AND se.document_id = :document_id
           AND se.chunk_id = doomed.chunk_id
           AND EXISTS (
               SELECT 1 FROM documents d
                WHERE d.document_id = se.document_id AND d.workspace_id = se.workspace_id
                  AND d.deleted_at IS NOT NULL)
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")

_DELETE_KB_SCOPE = text("""
    WITH doomed AS (
        SELECT se2.chunk_id FROM search_entries se2
         WHERE se2.workspace_id = :workspace_id AND se2.kb_id = :kb_id
         LIMIT :limit
    ), deleted AS (
        DELETE FROM search_entries se USING doomed
         WHERE se.workspace_id = :workspace_id AND se.kb_id = :kb_id
           AND se.chunk_id = doomed.chunk_id
           AND EXISTS (
               SELECT 1 FROM knowledge_bases k
                WHERE k.kb_id = se.kb_id AND k.workspace_id = se.workspace_id
                  AND k.deleted_at IS NOT NULL)
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")


async def delete_scope_entries(
    connection: AsyncConnection,
    *,
    workspace_id: UUID,
    kb_id: UUID,
    document_id: UUID | None,
    batch_size: int,
) -> int:
    """按文档（``document_id`` 非空）或整库分批删除索引条目，返回本次删除行数。"""
    statement = _DELETE_DOCUMENT_SCOPE if document_id is not None else _DELETE_KB_SCOPE
    parameters: dict[str, object] = {
        "workspace_id": workspace_id,
        "kb_id": kb_id,
        "limit": batch_size,
    }
    if document_id is not None:
        parameters["document_id"] = document_id
    result = await connection.execute(statement, parameters)
    return result.scalar_one()


async def upsert_entries(
    connection: AsyncConnection, generation_id: UUID, entries: Sequence[SearchEntry]
) -> int:
    encoded = json.dumps([entry.model_dump(mode="json") for entry in entries], allow_nan=False)
    result = await connection.execute(_UPSERT, {"entries": encoded, "generation_id": generation_id})
    written = result.scalar_one()
    if written != len(entries):
        raise ValueError("目标索引代次不可写，或与索引批次的工作区、知识库或 Embedding 配置不一致")
    return written


async def delete_version_entries(
    connection: AsyncConnection, ref: VersionRef, generation_id: UUID | None = None
) -> int:
    parameters = {
        "workspace_id": ref.workspace_id,
        "kb_id": ref.kb_id,
        "document_id": ref.document_id,
        "version_id": ref.version_id,
    }
    generation_filter = ""
    if generation_id is not None:
        parameters["generation_id"] = generation_id
        generation_filter = " AND generation_id = :generation_id"
    result = await connection.execute(
        text(_DELETE.format(generation_filter=generation_filter)), parameters
    )
    return result.scalar_one()
