"""knowledge_bases 读写。

仓储层只做数据访问：不校验权限（由上层 service 经 AuthzPort 完成）、
不控制事务边界（session 由调用方注入）。同工作区名称唯一由数据库唯一约束兜底，
重复插入会抛 IntegrityError，由 service 捕获后映射为 409。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.knowledge.models import KnowledgeBase


class KnowledgeBaseRepository:
    """知识库仓储；所有方法都要求调用方传入已开启的 AsyncSession。"""

    async def get(self, db: AsyncSession, kb_id: uuid.UUID) -> KnowledgeBase | None:
        """按主键取知识库；不存在返回 None。"""
        return await db.get(KnowledgeBase, kb_id)

    async def get_active_by_name(
        self, db: AsyncSession, workspace_id: uuid.UUID, name: str
    ) -> KnowledgeBase | None:
        """按工作区 + 名称取未删除知识库，用于同名冲突校验。"""
        result = await db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.name == name,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def add(self, db: AsyncSession, kb: KnowledgeBase) -> KnowledgeBase:
        """新增知识库并 flush，使 kb_id 等默认值即时可用。"""
        db.add(kb)
        await db.flush()
        return kb

    async def list_active(
        self, db: AsyncSession, workspace_id: uuid.UUID
    ) -> list[KnowledgeBase]:
        """列出工作区下所有未删除知识库。

        第一阶段不做分页，直接全量返回（列表量小）；
        后续大数据量再接入 shared/web/pagination.py 做 keyset 分页。
        """
        result = await db.execute(
            select(KnowledgeBase)
            .where(
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.deleted_at.is_(None),
            )
            .order_by(KnowledgeBase.created_at.desc())
        )
        return list(result.scalars().all())
