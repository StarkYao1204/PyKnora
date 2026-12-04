"""将索引写入端口接入调用方事务。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.models import EmbeddingMigrationPlan
from pyknora.contracts.retrieval import SearchEntry
from pyknora.modules.retrieval.index_writer import (
    delete_scope_entries,
    delete_version_entries,
    upsert_entries,
)

if TYPE_CHECKING:
    from uuid import UUID

    from pyknora.contracts.knowledge import AttemptRef, VersionRef


class PostgresIndexWriter:
    def __init__(
        self,
        connection_for: Callable[[object], AsyncConnection],
        assert_current_attempt: Callable[[AttemptRef, SearchEntry, object], Awaitable[None]],
    ) -> None:
        self._connection_for = connection_for
        self._assert_current_attempt = assert_current_attempt

    async def upsert_pending(
        self,
        attempt: AttemptRef,
        generation_id: UUID,
        entries: Sequence[SearchEntry],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> int:
        if migration_plan is not None:
            if migration_plan.workspace_id != attempt.workspace_id:
                raise ValueError("迁移计划与本次写入的工作区不一致")
            if migration_plan.to_config_id != entries[0].embedding_config_id:
                raise ValueError("迁移计划的目标配置与索引批次不一致")
        if not entries:
            return 0

        first = entries[0]
        if (first.ref.workspace_id, first.ref.version_id) != (
            attempt.workspace_id,
            attempt.target_id,
        ):
            raise ValueError("索引批次与本次入库尝试的工作区或目标版本不一致")

        expected_scope = (
            first.ref.workspace_id,
            first.ref.kb_id,
            first.ref.document_id,
            first.ref.version_id,
            first.embedding_config_id,
            first.dimension,
        )
        for entry in entries:
            scope = (
                entry.ref.workspace_id,
                entry.ref.kb_id,
                entry.ref.document_id,
                entry.ref.version_id,
                entry.embedding_config_id,
                entry.dimension,
            )
            if scope != expected_scope:
                raise ValueError("索引批次必须属于同一文档版本与 Embedding 配置")
        if len({entry.ref.chunk_id for entry in entries}) != len(entries):
            raise ValueError("索引批次包含重复切片")

        # B 的回调在同一事务中复核并锁定当前尝试及其文档版本。
        await self._assert_current_attempt(attempt, first, tx)
        return await upsert_entries(self._connection_for(tx), generation_id, entries)

    async def delete_version(
        self, ref: VersionRef, tx: object, generation_id: UUID | None = None
    ) -> int:
        return await delete_version_entries(self._connection_for(tx), ref, generation_id)

    async def delete_scope(
        self,
        *,
        workspace_id: UUID,
        kb_id: UUID,
        document_id: UUID | None,
        limit: int,
        tx: object,
    ) -> int:
        """删除清理入口：按文档或整库回收索引条目（带软删守卫，分批）。"""
        return await delete_scope_entries(
            self._connection_for(tx),
            workspace_id=workspace_id,
            kb_id=kb_id,
            document_id=document_id,
            batch_size=limit,
        )
