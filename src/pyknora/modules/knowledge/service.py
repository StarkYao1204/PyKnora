"""知识库业务层：FR-S1-01 的 CRUD 闭环。

本阶段只做「创建 / 列表 / 查询 / 更新」；删除级联（阻断在途任务、登记清理）
依赖 A/C 的端口，留待 M1 联调前接入。权限校验经 AuthzPort 完成，仓储层不校验。

【分层约束（重要）】
- 本层对外**禁止返回 ORM 实体**，一律转为契约 DTO（KbView）输出；
  ORM 实体只在本层/仓储层内部流转，不得越过 service 边界泄露给 api 层或调用方。
- 状态类字段在业务层使用契约枚举（VersionStatus 等），落库前转 .value 字符串。

【事务边界（重要）】
- grant_creator 的职责是【写入 KbAccess 库归属授权（MANAGE 级）】，不是 can_create_kb
  校验接口；AuthzPort 契约当前并无 require_can_create_knowledge_base() 方法。
- 创建路径把 grant_creator 移入 _tx() 事务内、经 transaction_from(db) 复用同一连接，
  使「登记库归属授权」与「落知识库」同事务提交/回滚，保证原子性。
- 原子性成立的前提是 D 侧 AuthzAdapter._session(tx) 支持复用外层事务；已核实其 tx
  参数为 Transaction（shared/db/transaction.py），_session 内 yield tx.session 复用连接，
  故传 transaction_from(db) 成立。
- 【遗留】can_create_kb 越权校验（无建库权限的 CON、USE 角色）目前未接入，需 D 侧
  补充端口后再接；本阶段测试仅覆盖 grant_creator 已实现的授权登记行为。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import GrantLevel, VersionStatus
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import DocumentView, KbView, VersionView
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase, Source
from pyknora.modules.knowledge.repository import (
    DocumentRepository,
    KnowledgeBaseRepository,
    SourceRepository,
    VersionRepository,
)
from pyknora.shared.db.transaction import transaction_from
from pyknora.shared.web.errors import conflict, not_found


def _to_view(kb: KnowledgeBase) -> KbView:
    """ORM 实体 → DTO 的纯转换函数（无副作用，便于测试）。"""
    return KbView(
        kb_id=kb.kb_id,
        workspace_id=kb.workspace_id,
        name=kb.name,
        description=kb.description,
        created_at=kb.created_at,
    )


class KnowledgeService:
    """知识库 CRUD 服务；注入 AuthzPort 做权限，注入 sessionmaker 控制事务。

    与 TenancyService 完全一致：session_factory 用 sqlalchemy.orm.sessionmaker[AsyncSession]。
    """

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        authz: AuthzPort,
        *,
        on_kb_deleted: Callable[[uuid.UUID, uuid.UUID, AsyncSession], Awaitable[None]]
        | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._kb = KnowledgeBaseRepository()
        self._docs = DocumentRepository()
        self._on_kb_deleted = on_kb_deleted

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
        self,
        ctx: AuthContext,
        *,
        name: str,
        description: str | None = None,
    ) -> KbView:
        """创建知识库；经 grant_creator 登记库归属授权（MANAGE 级）。

        grant_creator 只写入 KbAccess 授权（不校验 can_create_kb）；移入事务内并传
        transaction_from(db) 复用连接，与建库同事务原子提交。can_create_kb 越权校验
        待 D 侧补充端口后接入（见模块 docstring【遗留】）。
        """
        kb_id = uuid.uuid4()  # 先定主键，供 grant_creator 登记库归属
        await self._authz.require_can_create_knowledge_base(ctx)
        async with self._tx() as db:
            # 1. 登记授权：grant_creator 写入 KbAccess（MANAGE 级），
            #    经 transaction_from(db) 复用本事务连接，与下方落库同提交/回滚。
            await self._authz.grant_creator(ctx, kb_id, tx=transaction_from(db))
            # 2. 同名冲突校验
            existing = await self._kb.get_active_by_name(db, ctx.workspace_id, name)
            if existing is not None:
                raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
            # 3. 落库
            kb = KnowledgeBase(
                kb_id=kb_id,
                workspace_id=ctx.workspace_id,
                name=name,
                description=description,
            )
            try:
                await self._kb.add(db, kb)
            except IntegrityError:
                # 并发兜底：唯一约束被抢占时同样映射为 409
                raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
        return _to_view(kb)

    async def list_knowledge_bases(self, ctx: AuthContext) -> list[KbView]:
        """列出当前工作区下的知识库（第一阶段全量返回）。"""
        async with self._tx() as db:
            rows = await self._kb.list_active(db, ctx.workspace_id)
        return [_to_view(kb) for kb in rows]

    async def get_knowledge_base(self, ctx: AuthContext, kb_id: uuid.UUID) -> KbView:
        """查询单个知识库；跨工作区或不存在返回 404（不泄露存在性）。"""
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
        """更新名称/描述；改名同样受同工作区名称唯一约束。"""
        async with self._tx() as db:
            kb = await self._kb.get(db, kb_id)
            if kb is None or kb.deleted_at is not None or kb.workspace_id != ctx.workspace_id:
                raise not_found("知识库不存在。")
            await self._authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)
            if name is not None and name != kb.name:
                existing = await self._kb.get_active_by_name(db, ctx.workspace_id, name)
                if existing is not None and existing.kb_id != kb_id:
                    raise conflict("KB_NAME_CONFLICT", "该工作区已存在同名知识库。")
                kb.name = name
            if description is not None:
                kb.description = description
            await db.flush()
        return _to_view(kb)

    async def delete_knowledge_base(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        *,
        confirm: bool = False,
    ) -> Ack:
        """安全级联删除知识库：需 MANAGE 权限，非空时需 confirm=True 二次确认。

        删除生效后立即软删知识库与关联文档，阻断列表、检索与引用访问，并触发索引清理回调。
        """
        await self._authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)
        now = datetime.now(UTC)
        async with self._tx() as db:
            kb = await self._kb.get(db, kb_id)
            if kb is None or kb.deleted_at is not None or kb.workspace_id != ctx.workspace_id:
                raise not_found("知识库不存在。")
            active_docs = await self._docs.list_active(db, kb_id)
            if active_docs and not confirm:
                raise conflict(
                    "KB_DELETE_CONFIRM_REQUIRED",
                    "知识库非空，删除前请确认（confirm=true）。",
                )
            for doc in active_docs:
                doc.deleted_at = now
                doc.active_version_id = None
            kb.deleted_at = now
            await db.flush()
            if self._on_kb_deleted is not None:
                await self._on_kb_deleted(ctx.workspace_id, kb_id, db)
        return Ack(ok=True)


def _to_document_view(doc: Document) -> DocumentView:
    """ORM 文档实体 → DocumentView DTO（纯函数，无副作用）。"""
    return DocumentView(
        document_id=doc.document_id,
        kb_id=doc.kb_id,
        workspace_id=doc.workspace_id,
        title=doc.title,
        source_type=doc.source_type,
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


class DocumentService:
    """文档生命周期服务（第一阶段：文档 CRUD + 版本登记，不含发布切换）。

    发布指针切换（active_version_id）与哈希口径分别依赖 C / A 端口，留待 P3/P4 接入；
    本类只保证「文档 + 版本」落库闭环。仓储层不校验权限（由上层经 AuthzPort 完成）。
    """

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        authz: AuthzPort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._docs = DocumentRepository()
        self._versions = VersionRepository()
        self._sources = SourceRepository()

    @asynccontextmanager
    async def _tx(self):
        """事务上下文：成功提交、异常回滚、最终关闭会话（同 KnowledgeService._tx）。"""
        session = self._session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def create_document(
        self,
        ctx: AuthContext,
        *,
        kb_id: uuid.UUID,
        title: str,
        source_type: str,
    ) -> DocumentView:
        """创建逻辑文档；同库同标题唯一（409）。workspace_id 取自 ctx。"""
        if self._authz is not None:
            await self._authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)
        async with self._tx() as db:
            existing = await self._docs.get_active_by_title(db, kb_id, title)
            if existing is not None:
                raise conflict("DOC_TITLE_CONFLICT", "该知识库已存在同名文档。")
            doc = Document(
                document_id=uuid.uuid4(),
                kb_id=kb_id,
                workspace_id=ctx.workspace_id,
                title=title,
                source_type=source_type,
            )
            await self._docs.add(db, doc)
        return _to_document_view(doc)

    async def get_document(self, ctx: AuthContext, document_id: uuid.UUID) -> DocumentView:
        """查询单个文档；跨工作区或不存在返回 404（不泄露存在性）。"""
        async with self._tx() as db:
            doc = await self._docs.get(db, document_id)
            if doc is None or doc.deleted_at is not None or doc.workspace_id != ctx.workspace_id:
                raise not_found("文档不存在。")
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.READ)
        return _to_document_view(doc)

    async def list_documents(self, ctx: AuthContext, kb_id: uuid.UUID) -> list[DocumentView]:
        """列出知识库内的所有未删除文档（第一阶段全量返回）。"""
        if self._authz is not None:
            await self._authz.require_kbs(ctx, [kb_id], GrantLevel.READ)
        async with self._tx() as db:
            rows = await self._docs.list_active(db, kb_id)
        return [_to_document_view(doc) for doc in rows]

    async def register_version(
        self,
        ctx: AuthContext,
        *,
        document_id: uuid.UUID,
        version_no: int,
        content_sha256: str,
        status: VersionStatus,
    ) -> VersionView:
        """登记文档版本（哈希由调用方 / VersionJudgePort 计算后传入）。

        同文档同哈希唯一约束兜底；重复哈希抛 409，由上层映射为幂等跳过。
        同步写入 sources 来源追溯记录（imported_by = ctx.actor_id），保证「版本 + 来源」
        同事务落库。
        """
        async with self._tx() as db:
            existing = await self._versions.get_by_hash(db, document_id, content_sha256)
            if existing is not None:
                raise conflict("VERSION_DUPLICATE", "该版本内容已存在（幂等跳过）。")
            # 归属校验：文档须存在且属于当前工作区
            doc = await self._docs.get(db, document_id)
            if doc is None or doc.deleted_at is not None or doc.workspace_id != ctx.workspace_id:
                raise not_found("文档不存在。")
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.WRITE)
            version = DocumentVersion(
                version_id=uuid.uuid4(),
                document_id=document_id,
                version_no=version_no,
                content_sha256=content_sha256,
                status=status.value,
            )
            await self._versions.add(db, version)
            # 来源追溯：随版本登记写入，锚点字段本阶段留空（依赖 A 的解析产物）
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
        """列出文档的所有版本（按版本号升序）；文档跨工作区/不存在返回 404。"""
        async with self._tx() as db:
            doc = await self._docs.get(db, document_id)
            if doc is None or doc.deleted_at is not None or doc.workspace_id != ctx.workspace_id:
                raise not_found("文档不存在。")
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.READ)
            rows = await self._versions.list_by_document(db, document_id)
        return [_to_version_view(v) for v in rows]

    async def delete_document(self, ctx: AuthContext, document_id: uuid.UUID) -> None:
        """软删除文档（标记 deleted_at，立即屏蔽普通访问）。"""
        async with self._tx() as db:
            doc = await self._docs.get(db, document_id)
            if doc is None or doc.deleted_at is not None or doc.workspace_id != ctx.workspace_id:
                raise not_found("文档不存在。")
            if self._authz is not None:
                await self._authz.require_kbs(ctx, [doc.kb_id], GrantLevel.WRITE)
            doc.deleted_at = datetime.now(UTC)
            doc.active_version_id = None
            await db.flush()
