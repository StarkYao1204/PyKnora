"""ContentReader 端口实现：生效版本集合与原文片段二次鉴权读取。

供检索与引用调用。两处都按文档归属过滤：
- ``active_scope``：普通用户的生效版本集合只包含自己上传的文档，管理员包含全部；
  检索的 SQL 以这个集合为前置过滤，他人的文档根本不进入召回。
- ``get_excerpt``：引用读取时实时二次鉴权（跨工作区 403、撤权 403、他人 / 不存在的文档 404、
  删除或覆盖导致的失效引用 410，一律拒绝）。

原文正文按三级降级取值：切片正文 → 整篇原文（切片存储上线前入库的历史数据）→ 空串。
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthorizedScope
from pyknora.contracts.knowledge import (
    ActiveScope,
    ContentReader,
    SourceExcerpt,
    SourceLocator,
    SourceRef,
)
from pyknora.modules.knowledge.models import Document, DocumentVersion
from pyknora.modules.knowledge.service import can_view_document
from pyknora.shared.web.errors import forbidden, not_found


class ContentReaderAdapter(ContentReader):
    """基于 documents / document_versions 表的 ContentReader 实现。"""

    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        *,
        read_version_text: Callable[[uuid.UUID, uuid.UUID], Awaitable[str]] | None = None,
        # 按 (workspace_id, version_id, chunk_id) 取精确切片正文与 locator，由装配层注入。
        # 为 None 时退回整篇全文，保证接线前 master 不会变红。
        read_chunk: Callable[
            [uuid.UUID, uuid.UUID, uuid.UUID], Awaitable[tuple[str, SourceLocator] | None]
        ]
        | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._read_version_text = read_version_text
        self._read_chunk = read_chunk

    async def active_scope(self, scope: AuthorizedScope, tx: object | None = None) -> ActiveScope:
        """根据授权范围 + 生效版本指针，返回可检索的生效版本集合（已按归属过滤）。"""
        ctx = scope.context
        statement = select(Document.document_id, Document.active_version_id).where(
            Document.workspace_id == ctx.workspace_id,
            Document.kb_id.in_(scope.kb_ids),
            Document.deleted_at.is_(None),
        )
        if not ctx.is_admin:
            # 普通用户只检索自己上传的文档；归属人为空的存量文档只对管理员可见。
            statement = statement.where(Document.owner_user_id == ctx.actor_id)
        async with self._session_factory() as db:
            rows = await db.execute(statement)
            active_ids = frozenset(vid for _, vid in rows.all() if vid is not None)
        return ActiveScope(scope=scope, active_version_ids=active_ids)

    async def get_excerpt(
        self,
        ctx: AuthContext,
        source_ref: SourceRef,
        *,
        quote_hash: str | None = None,
    ) -> SourceExcerpt:
        """实时二次鉴权后返回原文片段。

        状态码口径：跨工作区 403；不存在或同工作区内他人的文档 404；
        文档已删除、或该版本已被新版本取代（引用失效）410 VERSION_UNAVAILABLE；
        传了 ``quote_hash`` 且与当前正文不一致时同样 410（引用内容已变化）。
        """
        async with self._session_factory() as db:
            version = await db.get(DocumentVersion, source_ref.version_id)
            if version is None:
                raise not_found("版本不存在。")
            doc = await db.get(Document, version.document_id)
            if doc is None:
                raise not_found("文档不存在。")
            if doc.workspace_id != ctx.workspace_id:
                raise forbidden()
            if not can_view_document(doc, ctx):
                # 同工作区内他人的文档：按不存在处理。
                raise not_found("文档不存在。")
            # 版本有效性：仅当其为文档当前生效版本才允许返回原文
            if doc.deleted_at is not None or doc.active_version_id != version.version_id:
                raise DomainError(ErrorCode.VERSION_UNAVAILABLE, "版本已失效。")

            # 正文取值三级降级：
            # 1) 有切片回调 → 按 chunk_id 取精确切片正文 + 真实 locator；
            # 2) 切片缺失（改造前入库的历史数据）→ 退回整篇全文，保证引用不 500；
            # 3) 都没有 → 空串。
            text_content = ""
            locator = SourceLocator(kind="SECTION", section_path=[doc.title])
            if self._read_chunk is not None:
                # 传 version_id 让切片读取校验 chunk 归属，避免跨版本/跨文档读取。
                record = await self._read_chunk(
                    ctx.workspace_id, version.version_id, source_ref.chunk_id
                )
                if record is not None:
                    text_content, locator = record
                elif self._read_version_text is not None:
                    text_content = await self._read_version_text(
                        ctx.workspace_id, version.version_id
                    )
            elif self._read_version_text is not None:
                text_content = await self._read_version_text(ctx.workspace_id, version.version_id)

            digest = hashlib.sha256(text_content.encode("utf-8")).hexdigest()
            if quote_hash is not None and quote_hash != digest:
                raise DomainError(ErrorCode.VERSION_UNAVAILABLE, "引用内容已变化。")

            excerpt = SourceExcerpt(
                ref=source_ref,
                title=doc.title,
                locator=locator,
                text=text_content,
                quote_hash=digest,
            )
        return excerpt
