"""知识库与文档业务层。

权限口径（两角色 + 文档归属）：
- 知识库：建库、改库、删库仅管理员；工作区内所有成员都能看到库列表。
  库属于别的工作区 → 403；不存在或已删除 → 404。
- 文档：普通用户只能看到自己上传的文档（归属人是自己）；管理员看得到全部。
  同工作区内访问他人文档一律按「不存在」返回 404；跨工作区 403。
- 本层对外**禁止返回 ORM 实体**，一律转为契约 DTO 输出。
- 唯一性由数据库约束兜底；版本号在事务内分配（先锁文档行），并发上传不会重号。
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import AuditOutcome, GrantLevel, VersionStatus
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import (
    ContentMaintenance,
    DocumentView,
    JobPayloadV1,
    KbView,
    VersionView,
)
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase, Source
from pyknora.modules.knowledge.repository import (
    DocumentRepository,
    KnowledgeBaseRepository,
    SourceRepository,
    VersionRepository,
)
from pyknora.shared.web.errors import conflict, forbidden, not_found


def _to_view(kb: KnowledgeBase) -> KbView:
    """ORM 实体 → DTO 的纯转换函数（无副作用，便于测试）。"""
    return KbView(
        kb_id=kb.kb_id,
        workspace_id=kb.workspace_id,
        name=kb.name,
        description=kb.description,
        created_at=kb.created_at,
    )


def _to_document_view(doc: Document) -> DocumentView:
    """ORM 文档实体 → DocumentView DTO（纯函数，无副作用）。"""
    return DocumentView(
        document_id=doc.document_id,
        kb_id=doc.kb_id,
        workspace_id=doc.workspace_id,
        title=doc.title,
        source_type=doc.source_type,
        owner_user_id=doc.owner_user_id,
        active_version_id=doc.active_version_id,
        created_at=doc.created_at,
    )


def _to_version_view(version: DocumentVersion) -> VersionView:
    """ORM 版本实体 → VersionView DTO（纯函数，无副作用）。"""
    return VersionView(
        version_id=version.version_id,
        document_id=version.document_id,
        version_no=version.version_no,
        content_sha256=version.content_sha256,
        status=version.status,
        created_at=version.created_at,
    )


def can_view_document(doc: Document, ctx: AuthContext) -> bool:
    """文档是否对当前用户可见：管理员看全部；普通用户只看归属人是自己的。"""
    return ctx.is_admin or (doc.owner_user_id is not None and doc.owner_user_id == ctx.actor_id)


async def _dispatch_cleanup(
    maintenance: ContentMaintenance | None, payload: JobPayloadV1 | None
) -> None:
    """删除提交后投递清理任务；未注入维护端口（单测）或没有载荷时跳过。"""
    if maintenance is not None and payload is not None:
        await maintenance.dispatch(payload)


class KnowledgeService:
    """知识库 CRUD 服务；注入 AuthzPort 做权限，注入 sessionmaker 控制事务。"""

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        authz: AuthzPort,
        audit: AuditPort | None = None,
        maintenance: ContentMaintenance | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._audit = audit
        self._maintenance = maintenance
        self._kb = KnowledgeBaseRepository()
        self._docs = DocumentRepository()

    async def _audit_kb(self, ctx: AuthContext, action: str, kb_id: uuid.UUID) -> None:
        if self._audit is None:
            return
        try:
            await self._audit.record(
                ctx, action, AuditOutcome.SUCCESS, target_type="KNOWLEDGE_BASE", target_id=kb_id
            )
        except Exception:  # noqa: BLE001 - 审计是旁路
            pass

    @asynccontextmanager
    async def _tx(self):
        """事务上下文：成功提交、异常回滚、最终关闭会话（同 TenancyService._tx）。"""
        session = self._session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def create_knowledge_base(
        self, ctx: AuthContext, *, name: str, description: str | None = None
    ) -> KbView:
        """建库：仅管理员；同工作区名称唯一。"""
        await self._authz.require_can_create_knowledge_base(ctx)
        kb = KnowledgeBase(
            kb_id=uuid.uuid4(),
            workspace_id=ctx.workspace_id,
            name=name,
            description=description,
        )
        async with self._tx() as db:
            # 同名冲突校验
            existing = await self._kb.get_active_by_name(db, ctx.workspace_id, name)
            if existing is not None:
                raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
            try:
                await self._kb.add(db, kb)
            except IntegrityError:
                # 并发兜底：唯一约束被抢占时同样映射为 409
                raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
        await self._audit_kb(ctx, "KB_CREATED", kb.kb_id)
        return _to_view(kb)

    async def list_knowledge_bases(self, ctx: AuthContext) -> list[KbView]:
        """列出当前工作区下的知识库（工作区内所有成员可见）。"""
        async with self._tx() as db:
            rows = await self._kb.list_active(db, ctx.workspace_id)
        return [_to_view(kb) for kb in rows]

    async def get_knowledge_base(self, ctx: AuthContext, kb_id: uuid.UUID) -> KbView:
        """查询单个知识库：跨工作区 403，不存在或已删除 404。"""
        await self._authz.require_kbs(ctx, [kb_id], GrantLevel.READ)
        async with self._tx() as db:
            kb = await self._kb.get(db, kb_id)
            if kb is None or kb.deleted_at is not None or kb.workspace_id != ctx.workspace_id:
                raise not_found("知识库不存在。")
        return _to_view(kb)

    async def update_knowledge_base(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> KbView:
        """更新名称 / 描述：仅管理员；改名同样受同工作区名称唯一约束。"""
        await self._authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)
        async with self._tx() as db:
            kb = await self._kb.get(db, kb_id)
            if kb is None or kb.deleted_at is not None or kb.workspace_id != ctx.workspace_id:
                raise not_found("知识库不存在。")
            if name is not None and name != kb.name:
                existing = await self._kb.get_active_by_name(db, ctx.workspace_id, name)
                if existing is not None and existing.kb_id != kb_id:
                    raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
                kb.name = name
            if description is not None:
                kb.description = description
            await db.flush()
        await self._audit_kb(ctx, "KB_UPDATED", kb_id)
        return _to_view(kb)

    async def delete_knowledge_base(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        *,
        confirm: bool = False,
    ) -> Ack:
        """删库：仅管理员；非空时需 confirm=True 二次确认。

        删除生效后立即软删知识库与关联文档（不论归属），阻断列表、检索与引用访问。
        """
        await self._authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)
        now = datetime.now(UTC)
        payload = None
        async with self._tx() as db:
            kb = await self._kb.get(db, kb_id)
            if kb is None or kb.deleted_at is not None or kb.workspace_id != ctx.workspace_id:
                raise not_found("知识库不存在。")
            active_docs = await self._docs.list_active(db, kb_id)
            if active_docs and not confirm:
                raise conflict(
                    "CONFIRMATION_REQUIRED",
                    "知识库非空，删除前请确认（confirm=true）。",
                )
            for doc in active_docs:
                doc.deleted_at = now
                doc.active_version_id = None
            kb.deleted_at = now
            await db.flush()
            if self._maintenance is not None:
                # 任务行与软删同事务：软删提交则清理一定被登记。
                payload = await self._maintenance.schedule_kb_cleanup(ctx, kb_id, tx=db)
        await _dispatch_cleanup(self._maintenance, payload)
        await self._audit_kb(ctx, "KB_DELETED", kb_id)
        return Ack(ok=True)


class DocumentService:
    """文档生命周期服务：文档 CRUD + 版本登记（不含发布切换，发布由入库流水线完成）。"""

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        authz: AuthzPort | None = None,
        maintenance: ContentMaintenance | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._maintenance = maintenance
        self._docs = DocumentRepository()
        self._versions = VersionRepository()
        self._sources = SourceRepository()

    @asynccontextmanager
    async def _tx(self):
        """事务上下文：成功提交、异常回滚、最终关闭会话。"""
        session = self._session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def _visible_document(
        self, db: AsyncSession, ctx: AuthContext, document_id: uuid.UUID
    ) -> Document:
        """取一份对当前用户可见的文档。

        跨工作区 → 403；不存在、已删除或同工作区内他人的 → 404（当作不存在）。
        """
        doc = await self._docs.get(db, document_id)
        if doc is not None and doc.deleted_at is None and doc.workspace_id != ctx.workspace_id:
            raise forbidden()
        if doc is None or doc.deleted_at is not None or not can_view_document(doc, ctx):
            raise not_found("文档不存在。")
        return doc

    async def create_document(
        self,
        ctx: AuthContext,
        *,
        kb_id: uuid.UUID,
        title: str,
        source_type: str,
    ) -> DocumentView:
        """创建逻辑文档，归属人是当前用户；同库、同归属人、同标题唯一（409）。"""
        if self._authz is not None:
            await self._authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)
        doc = Document(
            document_id=uuid.uuid4(),
            kb_id=kb_id,
            workspace_id=ctx.workspace_id,
            title=title,
            source_type=source_type,
            owner_user_id=ctx.actor_id,
        )
        async with self._tx() as db:
            existing = await self._docs.get_active_by_title(db, kb_id, ctx.actor_id, title)
            if existing is not None:
                raise conflict("DOC_TITLE_CONFLICT", "你在该知识库已上传过同名文档。")
            try:
                await self._docs.add(db, doc)
            except IntegrityError:
                # 并发兜底：同名文档的唯一索引被抢占
                raise conflict("DOC_TITLE_CONFLICT", "你在该知识库已上传过同名文档。")
        return _to_document_view(doc)

    async def get_document(self, ctx: AuthContext, document_id: uuid.UUID) -> DocumentView:
        """查询单个文档；他人文档与不存在的都返回 404（不泄露存在性）。"""
        async with self._tx() as db:
            doc = await self._visible_document(db, ctx, document_id)
        return _to_document_view(doc)

    async def list_documents(self, ctx: AuthContext, kb_id: uuid.UUID) -> list[DocumentView]:
        """列出知识库内的未删除文档：管理员看到全部，普通用户只看到自己上传的。"""
        if self._authz is not None:
            await self._authz.require_kbs(ctx, [kb_id], GrantLevel.READ)
        owner = None if ctx.is_admin else ctx.actor_id
        async with self._tx() as db:
            rows = await self._docs.list_active(db, kb_id, owner_user_id=owner)
        return [_to_document_view(doc) for doc in rows]

    async def register_version(
        self,
        ctx: AuthContext,
        *,
        document_id: uuid.UUID,
        content_sha256: str,
        status: VersionStatus,
        version_no: int | None = None,
    ) -> VersionView:
        """登记文档版本（哈希由调用方 / VersionJudgePort 计算后传入）。

        版本号默认在事务内分配：先锁住文档行再取「最大版本号 + 1」，并发上传不会重号；
        调用方也可以显式指定。同文档同哈希唯一约束兜底，重复哈希抛 409。
        同步写入 sources 来源追溯记录（imported_by = ctx.actor_id），与版本同事务落库。
        """
        async with self._tx() as db:
            doc = await self._docs.lock(db, ctx.workspace_id, document_id)
            if doc is None or not can_view_document(doc, ctx):
                raise not_found("文档不存在。")
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.WRITE)
            existing = await self._versions.get_by_hash(db, document_id, content_sha256)
            if existing is not None:
                raise conflict("VERSION_DUPLICATE", "该版本内容已存在（幂等跳过）。")
            version = DocumentVersion(
                version_id=uuid.uuid4(),
                document_id=document_id,
                version_no=version_no
                if version_no is not None
                else await self._versions.next_version_no(db, document_id),
                content_sha256=content_sha256,
                status=status.value,
            )
            try:
                await self._versions.add(db, version)
            except IntegrityError:
                raise conflict("VERSION_DUPLICATE", "该版本内容或版本号已存在。")
            # 来源追溯：随版本登记写入，锚点由入库流水线落在切片正文表。
            source = Source(
                source_id=uuid.uuid4(),
                workspace_id=doc.workspace_id,
                kb_id=doc.kb_id,
                document_id=doc.document_id,
                version_id=version.version_id,
                source_type=doc.source_type,
                locator=None,
                imported_by=ctx.actor_id,
                content_sha256=content_sha256,
            )
            await self._sources.add(db, source)
        return _to_version_view(version)

    async def list_versions(self, ctx: AuthContext, document_id: uuid.UUID) -> list[VersionView]:
        """列出文档的所有版本（按版本号升序）；他人文档与不存在的都返回 404。"""
        async with self._tx() as db:
            await self._visible_document(db, ctx, document_id)
            rows = await self._versions.list_by_document(db, document_id)
        return [_to_version_view(version) for version in rows]

    async def delete_document(self, ctx: AuthContext, document_id: uuid.UUID) -> None:
        """软删除文档（标记 deleted_at，立即屏蔽访问）；只能删自己上传的，管理员可删任何文档。"""
        payload = None
        async with self._tx() as db:
            doc = await self._visible_document(db, ctx, document_id)
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.WRITE)
            doc.deleted_at = datetime.now(UTC)
            doc.active_version_id = None
            await db.flush()
            if self._maintenance is not None:
                payload = await self._maintenance.schedule_document_cleanup(
                    ctx, doc.kb_id, document_id, tx=db
                )
        await _dispatch_cleanup(self._maintenance, payload)
