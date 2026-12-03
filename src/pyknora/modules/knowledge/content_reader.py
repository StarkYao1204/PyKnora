"""ContentReader 端口实现：生效版本集合与原文片段二次鉴权读取。

供检索（C）与引用（二次鉴权）调用。仅依赖 B 自己的表 + 已定稿契约，可独立完成。
【遗留】get_excerpt 返回的原文正文 text 依赖 A 侧解析/切片产物存储，本阶段无正文
数据来源，暂返回占位；待 A 的切片存储端口就绪后补齐。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.identity import AuthContext, AuthorizedScope
from pyknora.contracts.knowledge import (
    ActiveScope,
    ContentReader,
    SourceExcerpt,
    SourceLocator,
    SourceRef,
)
from pyknora.modules.knowledge.models import Document, DocumentVersion
from pyknora.shared.web.errors import forbidden, not_found


class ContentReaderAdapter(ContentReader):
    """基于 documents / document_versions 表的 ContentReader 实现。"""

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        *,
        read_version_text: Callable[[uuid.UUID, uuid.UUID], Awaitable[str]] | None = None,
        # 按 (workspace_id, chunk_id) 取精确切片正文与 locator，由装配层注入。
        # 为 None 时保持原行为（返回整篇全文），确保接线前 master 不会变红。
        read_chunk: Callable[
            [uuid.UUID, uuid.UUID], Awaitable[tuple[str, SourceLocator] | None]
        ]
        | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._read_version_text = read_version_text
        self._read_chunk = read_chunk

    async def active_scope(self, scope: AuthorizedScope, tx: object | None = None) -> ActiveScope:
        """根据授权范围 + 生效版本指针，返回可检索的生效版本集合。"""
        async with self._session_factory() as db:
            rows = await db.execute(
                select(Document.document_id, Document.active_version_id).where(
                    Document.workspace_id == scope.context.workspace_id,
                    Document.kb_id.in_(scope.kb_ids),
                    Document.deleted_at.is_(None),
                )
            )
            active_ids = frozenset(vid for _, vid in rows.all() if vid is not None)
        return ActiveScope(scope=scope, active_version_ids=active_ids)

    async def get_excerpt(self, ctx: AuthContext, source_ref: SourceRef) -> SourceExcerpt:
        """实时二次鉴权后返回原文片段；撤权/删除/覆盖则拒绝。"""
        async with self._session_factory() as db:
            version = await db.get(DocumentVersion, source_ref.version_id)
            if version is None:
                raise not_found("版本不存在。")
            doc = await db.get(Document, version.document_id)
            if doc is None or doc.deleted_at is not None:
                raise not_found("文档不存在。")
            if doc.workspace_id != ctx.workspace_id:
                raise forbidden()
            # 版本有效性：仅当其为文档当前生效版本才允许返回原文
            if doc.active_version_id != version.version_id:
                raise not_found("版本已失效。")

            # 正文取值三级降级：
            # 1) 有切片回调 → 按 chunk_id 取精确切片正文 + 真实 locator（本期目标）；
            # 2) 切片缺失（改造前入库的历史数据）→ 退回整篇全文，保证引用不 500；
            # 3) 都没有 → 空串（保持原占位行为）。
            text_content = ""
            locator = SourceLocator(kind="SECTION", section_path=[doc.title])
            if self._read_chunk is not None:
                record = await self._read_chunk(ctx.workspace_id, source_ref.chunk_id)
                if record is not None:
                    text_content, locator = record
                elif self._read_version_text is not None:
                    text_content = await self._read_version_text(
                        ctx.workspace_id, version.version_id
                    )
            elif self._read_version_text is not None:
                text_content = await self._read_version_text(ctx.workspace_id, version.version_id)

            excerpt = SourceExcerpt(
                ref=source_ref,
                title=doc.title,
                locator=locator,
                text=text_content,
            )
        return excerpt
