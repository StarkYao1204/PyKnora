"""PostgreSQL 双索引写入，事务由入库调用方管理。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.qa import SearchEntry

if TYPE_CHECKING:
    from pyknora.contracts.knowledge import VersionRef


_UPSERT = text("""
    WITH changed AS (
        INSERT INTO search_entries (
            workspace_id, kb_id, document_id, version_id, chunk_id,
            embedding_config_id, dimension, embedding, keyword_tokens, keyword_terms
        )
        SELECT source.workspace_id, source.kb_id, source.document_id, source.version_id,
               source.chunk_id, batch.embedding_config_id, batch.dimension,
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
        ON CONFLICT (workspace_id, version_id, chunk_id, embedding_config_id)
        DO UPDATE SET dimension = EXCLUDED.dimension,
                      embedding = EXCLUDED.embedding,
                      keyword_tokens = EXCLUDED.keyword_tokens,
                      keyword_terms = EXCLUDED.keyword_terms
        RETURNING 1
    )
    SELECT count(*) FROM changed
""")

_DELETE = text("""
    WITH deleted AS (
        DELETE FROM search_entries
        WHERE workspace_id = :workspace_id AND kb_id = :kb_id
          AND document_id = :document_id AND version_id = :version_id
        RETURNING 1
    )
    SELECT count(*) FROM deleted
""")


async def upsert_entries(
    connection: AsyncConnection, entries: Sequence[SearchEntry]
) -> int:
    encoded = json.dumps(
        [entry.model_dump(mode="json") for entry in entries], allow_nan=False
    )
    result = await connection.execute(_UPSERT, {"entries": encoded})
    return result.scalar_one()


async def delete_version_entries(connection: AsyncConnection, ref: VersionRef) -> int:
    result = await connection.execute(
        _DELETE,
        {
            "workspace_id": ref.workspace_id,
            "kb_id": ref.kb_id,
            "document_id": ref.document_id,
            "version_id": ref.version_id,
        },
    )
    return result.scalar_one()
