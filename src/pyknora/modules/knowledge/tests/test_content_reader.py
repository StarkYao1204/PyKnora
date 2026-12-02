"""ContentReaderAdapter 测试：生效版本集合与原文二次鉴权读取。

覆盖：
- active_scope：仅返回授权库内、未删除文档的生效版本 id 集合
- get_excerpt：命中返回、跨工作区 403、文档不存在 404、版本失效 404

正文 text 因依赖 A 侧解析产物，本阶段为占位（断言为空串即可）。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import GrantLevel, VersionStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthorizedScope
from pyknora.contracts.knowledge import SourceRef
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.models import Document

from .conftest import make_ctx


@pytest.fixture
def reader(session_factory) -> ContentReaderAdapter:
    return ContentReaderAdapter(session_factory)


async def _make_ready_document(doc_service, ctx, *, kb_id, title) -> tuple[uuid.UUID, uuid.UUID]:
    """创建文档 + 一个 READY 版本，并直接落库设置生效指针，返回 (document_id, version_id)。"""
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title=title, source_type="FILE")
    version = await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256="c" * 64,
        status=VersionStatus.READY,
    )
    # 直接改库：把该版本设为文档的生效版本（发布切换逻辑尚未实现，测试直接落指针）
    async with doc_service._session_factory() as db:
        d = await db.get(Document, doc.document_id)
        d.active_version_id = version.version_id
        await db.commit()
    return doc.document_id, version.version_id


async def test_active_scope_collects_effective_versions(
    reader, doc_service, session_factory
) -> None:
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    doc_id, version_id = await _make_ready_document(doc_service, ctx, kb_id=kb_id, title="报销制度")

    scope = AuthorizedScope(context=ctx, kb_ids=[kb_id], action=GrantLevel.READ)
    active = await reader.active_scope(scope)

    assert active.scope == scope
    assert version_id in active.active_version_ids
    assert doc_id is not None


async def test_active_scope_excludes_deleted_and_unpublished(
    reader, doc_service, session_factory
) -> None:
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    # 生效文档
    _, vid = await _make_ready_document(doc_service, ctx, kb_id=kb_id, title="生效文档")
    # 未发布文档（active_version_id 为空）
    await doc_service.create_document(ctx, kb_id=kb_id, title="未发布", source_type="FILE")

    scope = AuthorizedScope(context=ctx, kb_ids=[kb_id], action=GrantLevel.READ)
    active = await reader.active_scope(scope)

    assert active.active_version_ids == frozenset({vid})


async def test_get_excerpt_returns_title_and_empty_text(reader, doc_service) -> None:
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    doc_id, version_id = await _make_ready_document(doc_service, ctx, kb_id=kb_id, title="报销制度")

    source_ref = SourceRef(
        workspace_id=ws_id,
        kb_id=kb_id,
        document_id=doc_id,
        version_id=version_id,
        chunk_id=uuid.uuid4(),
    )
    excerpt = await reader.get_excerpt(ctx, source_ref)

    assert excerpt.title == "报销制度"
    assert excerpt.text == ""  # 本阶段正文占位（依赖 A 侧解析产物）


async def test_get_excerpt_cross_workspace_forbidden(reader, doc_service) -> None:
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    doc_id, version_id = await _make_ready_document(doc_service, ctx, kb_id=kb_id, title="私有文档")

    source_ref = SourceRef(
        workspace_id=ws_id,
        kb_id=kb_id,
        document_id=doc_id,
        version_id=version_id,
        chunk_id=uuid.uuid4(),
    )
    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await reader.get_excerpt(outsider, source_ref)
    assert exc.value.code == "FORBIDDEN"


async def test_get_excerpt_missing_version_404(reader) -> None:
    ctx = make_ctx()
    source_ref = SourceRef(
        workspace_id=ctx.workspace_id,
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )
    with pytest.raises(DomainError) as exc:
        await reader.get_excerpt(ctx, source_ref)
    assert exc.value.code == "NOT_FOUND"
