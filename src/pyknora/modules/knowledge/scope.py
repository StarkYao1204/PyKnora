"""KnowledgeScopePort 实现：校验知识库存在且未删除，并回答库属于哪个工作区。

鉴权层在放行库级动作前调用它，避免对不存在或已删除的库 ID 建立任何业务关系；
同时据此区分「库不存在（404）」与「库属于别的工作区（403）」。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.identity import KbAccess
from pyknora.modules.knowledge.models import KnowledgeBase
from pyknora.shared.db.transaction import Transaction


class KnowledgeScopeAdapter:
    def __init__(self, session_factory: sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def _session(self, tx: object | None) -> AsyncIterator[AsyncSession]:
        """tx 传入时复用外层事务（只读，不提交）；否则自开会话。"""
        if isinstance(tx, AsyncConnection):
            async with AsyncSession(bind=tx, join_transaction_mode="rollback_only") as session:
                yield session
        elif isinstance(tx, Transaction):
            yield tx.session
        elif tx is None:
            async with self._session_factory() as session:
                yield session
        else:
            raise TypeError(f"不支持的 tx 类型：{type(tx).__name__}")

    async def find_kb_access(
        self,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> dict[uuid.UUID, KbAccess]:
        """返回存在且未删除的库及其工作区/归属人；供鉴权判断 403/404 与个人库边界。"""
        wanted = list(dict.fromkeys(kb_ids))
        if not wanted:
            return {}
        async with self._session(tx) as session:
            rows = (
                await session.execute(
                    select(
                        KnowledgeBase.kb_id,
                        KnowledgeBase.workspace_id,
                        KnowledgeBase.owner_user_id,
                    ).where(
                        KnowledgeBase.kb_id.in_(wanted),
                        KnowledgeBase.deleted_at.is_(None),
                    )
                )
            ).all()
        return {
            kb_id: KbAccess(kb_id=kb_id, workspace_id=workspace_id, owner_user_id=owner_user_id)
            for kb_id, workspace_id, owner_user_id in rows
        }

    async def find_active_kbs(
        self,
        workspace_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> list[uuid.UUID]:
        """返回其中存在、属于该工作区且未删除的库 ID（保持传入顺序，去重）。"""
        wanted = list(dict.fromkeys(kb_ids))
        if not wanted:
            return []
        owners = await self.find_kb_workspaces(wanted, tx)
        return [kb_id for kb_id in wanted if owners.get(kb_id) == workspace_id]

    async def find_kb_workspaces(
        self,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> dict[uuid.UUID, uuid.UUID]:
        """返回其中存在且未删除的库及其所属工作区（不论是不是调用方的工作区）。"""
        wanted = list(dict.fromkeys(kb_ids))
        if not wanted:
            return {}
        async with self._session(tx) as session:
            rows = (
                await session.execute(
                    select(KnowledgeBase.kb_id, KnowledgeBase.workspace_id).where(
                        KnowledgeBase.kb_id.in_(wanted),
                        KnowledgeBase.deleted_at.is_(None),
                    )
                )
            ).all()
        return {kb_id: owner for kb_id, owner in rows}
