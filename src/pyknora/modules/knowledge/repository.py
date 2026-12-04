"""knowledge_bases / documents / document_versions / sources 读写。

仓储层只做数据访问：不校验权限（由上层 service 经 AuthzPort 与归属过滤完成）、
不控制事务边界（session 由调用方注入）。唯一性由数据库约束兜底，
重复插入会抛 IntegrityError，由 service 捕获后映射为 409。
"""

from __future__ import annotations

import uuid

from sqlalchemy import String, Uuid, column, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase, Source

# 只读用户显示名：用轻量表定义避免跨模块 import identity 的 ORM。
_USERS = table(
    "users",
    column("user_id", Uuid),
    column("display_name", String),
)


_WORKSPACE_MEMBERS = table(
    "workspace_members",
    column("workspace_id", Uuid),
    column("user_id", Uuid),
    column("enabled"),
)


class KnowledgeBaseRepository:
    """知识库仓储；所有方法都要求调用方传入已开启的 AsyncSession。"""

    async def get(self, db: AsyncSession, kb_id: uuid.UUID) -> KnowledgeBase | None:
        """按主键取知识库；不存在返回 None。"""
        return await db.get(KnowledgeBase, kb_id)

    async def get_active_by_owner(
        self, db: AsyncSession, workspace_id: uuid.UUID, owner_user_id: uuid.UUID
    ) -> KnowledgeBase | None:
        """取某用户的个人知识库（未删除）；每用户至多一个。"""
        result = await db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.owner_user_id == owner_user_id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def get_active_by_name(
        self, db: AsyncSession, workspace_id: uuid.UUID, name: str
    ) -> KnowledgeBase | None:
        """按工作区 + 名称取未删除知识库；名称不再唯一，仅供生成可读名称时避让。"""
        result = await db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.name == name,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        return result.scalars().first()

    async def display_name_of(self, db: AsyncSession, user_id: uuid.UUID) -> str | None:
        try:
            return await db.scalar(select(_USERS.c.display_name).where(_USERS.c.user_id == user_id))
        except Exception:  # noqa: BLE001 - 局部测试库可能没有 users 表
            return None

    async def member_enabled(
        self, db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        """归属成员必须存在且启用（管理员代建用户库时校验）。"""
        value = await db.scalar(
            select(_WORKSPACE_MEMBERS.c.enabled).where(
                _WORKSPACE_MEMBERS.c.workspace_id == workspace_id,
                _WORKSPACE_MEMBERS.c.user_id == user_id,
            )
        )
        return bool(value)

    async def display_names(
        self, db: AsyncSession, user_ids: set[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        if not user_ids:
            return {}
        try:
            rows = (
                await db.execute(
                    select(_USERS.c.user_id, _USERS.c.display_name).where(
                        _USERS.c.user_id.in_(user_ids)
                    )
                )
            ).all()
        except Exception:  # noqa: BLE001 - 局部测试库可能没有 users 表
            return {}
        return {user_id: name for user_id, name in rows if name is not None}

    async def add(self, db: AsyncSession, kb: KnowledgeBase) -> KnowledgeBase:
        """新增知识库并 flush，使 kb_id 等默认值即时可用。"""
        db.add(kb)
        await db.flush()
        return kb

    async def list_active(
        self,
        db: AsyncSession,
        workspace_id: uuid.UUID,
        *,
        owner_user_id: uuid.UUID | None = None,
    ) -> list[KnowledgeBase]:
        """列出工作区下未删除知识库；给了归属人就只列该归属人的。"""
        query = select(KnowledgeBase).where(
            KnowledgeBase.workspace_id == workspace_id,
            KnowledgeBase.deleted_at.is_(None),
        )
        if owner_user_id is not None:
            query = query.where(KnowledgeBase.owner_user_id == owner_user_id)
        result = await db.execute(query.order_by(KnowledgeBase.created_at.desc()))
        return list(result.scalars().all())


class DocumentRepository:
    """documents 表读写；session 由调用方注入，不校验权限、不控制事务。"""

    async def get(self, db: AsyncSession, document_id: uuid.UUID) -> Document | None:
        """按主键取逻辑文档；不存在返回 None。"""
        return await db.get(Document, document_id)

    async def lock(
        self, db: AsyncSession, workspace_id: uuid.UUID, document_id: uuid.UUID
    ) -> Document | None:
        """取未删除的文档并锁住该行，用于串行化同一文档的版本登记。"""
        result = await db.execute(
            select(Document)
            .where(
                Document.document_id == document_id,
                Document.workspace_id == workspace_id,
                Document.deleted_at.is_(None),
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_active_by_title(
        self, db: AsyncSession, kb_id: uuid.UUID, owner_user_id: uuid.UUID, title: str
    ) -> Document | None:
        """同库、同归属人、同文件名的未删除文档（同名文档互不干扰，所以归属人参与识别）。"""
        result = await db.execute(
            select(Document).where(
                Document.kb_id == kb_id,
                Document.owner_user_id == owner_user_id,
                Document.title == title,
                Document.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def add(self, db: AsyncSession, doc: Document) -> Document:
        """新增逻辑文档并 flush。"""
        db.add(doc)
        await db.flush()
        return doc

    async def list_active(
        self, db: AsyncSession, kb_id: uuid.UUID, *, owner_user_id: uuid.UUID | None = None
    ) -> list[Document]:
        """列出知识库内所有未删除文档；给了归属人就只列该归属人的。"""
        query = select(Document).where(Document.kb_id == kb_id, Document.deleted_at.is_(None))
        if owner_user_id is not None:
            query = query.where(Document.owner_user_id == owner_user_id)
        result = await db.execute(query.order_by(Document.created_at.desc()))
        return list(result.scalars().all())


class VersionRepository:
    """document_versions 表读写。"""

    async def get(self, db: AsyncSession, version_id: uuid.UUID) -> DocumentVersion | None:
        """按主键取版本；不存在返回 None。"""
        return await db.get(DocumentVersion, version_id)

    async def get_by_hash(
        self, db: AsyncSession, document_id: uuid.UUID, content_sha256: str
    ) -> DocumentVersion | None:
        """同文档同哈希版本，用于幂等去重（VersionJudgePort 判定 UNCHANGED 的落库依据）。"""
        result = await db.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.content_sha256 == content_sha256,
            )
        )
        return result.scalar_one_or_none()

    async def next_version_no(self, db: AsyncSession, document_id: uuid.UUID) -> int:
        """该文档的下一个版本号 = 当前最大版本号 + 1。调用方须已锁住文档行。"""
        current = await db.scalar(
            select(func.max(DocumentVersion.version_no)).where(
                DocumentVersion.document_id == document_id
            )
        )
        return int(current or 0) + 1

    async def list_by_document(
        self, db: AsyncSession, document_id: uuid.UUID
    ) -> list[DocumentVersion]:
        """列出文档的所有版本，按版本号升序。"""
        result = await db.execute(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.asc())
        )
        return list(result.scalars().all())

    async def add(self, db: AsyncSession, version: DocumentVersion) -> DocumentVersion:
        """新增版本并 flush。"""
        db.add(version)
        await db.flush()
        return version


class SourceRepository:
    """sources 表写入；来源记录随版本登记，查询由引用读取走 document_chunks。"""

    async def add(self, db: AsyncSession, source: Source) -> Source:
        """新增来源追溯记录并 flush。"""
        db.add(source)
        await db.flush()
        return source
