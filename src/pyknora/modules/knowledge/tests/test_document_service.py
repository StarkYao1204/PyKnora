"""DocumentService 文档/版本登记测试（FR-S1-02 第一阶段）。

覆盖：
- create_document：返回 DTO、同库同标题 409、跨库同名放行
- register_version：返回 DTO、同哈希幂等去重 409、status 落库为 .value 字符串

不依赖 A/C/D 端口；哈希由调用方传入（模拟 VersionJudgePort 计算后的结果）。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from pyknora.contracts.enums import VersionStatus
from pyknora.contracts.errors import DomainError
from pyknora.modules.knowledge.models import Document, Source

from .conftest import make_ctx

_HASH_A = "a" * 64


async def test_create_document_returns_view(doc_service) -> None:
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)

    view = await doc_service.create_document(ctx, kb_id=kb_id, title="报销制度", source_type="FILE")

    assert view.title == "报销制度"
    assert view.kb_id == kb_id
    assert view.workspace_id == ws_id
    assert view.source_type == "FILE"
    assert view.active_version_id is None
    assert view.document_id is not None


async def test_create_document_same_title_conflict(doc_service) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()

    await doc_service.create_document(ctx, kb_id=kb_id, title="同名文档", source_type="FILE")
    with pytest.raises(DomainError) as exc:
        await doc_service.create_document(ctx, kb_id=kb_id, title="同名文档", source_type="FILE")
    assert exc.value.code == "DOC_TITLE_CONFLICT"


async def test_create_document_same_title_in_different_kb_allowed(doc_service) -> None:
    kb_a = uuid.uuid4()
    kb_b = uuid.uuid4()
    ctx = make_ctx()

    await doc_service.create_document(ctx, kb_id=kb_a, title="同名文档", source_type="FILE")
    # 不同知识库允许同名
    view = await doc_service.create_document(ctx, kb_id=kb_b, title="同名文档", source_type="FILE")
    assert view.kb_id == kb_b


async def test_register_version_returns_view(doc_service) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="报销制度", source_type="FILE")

    view = await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )

    assert view.document_id == doc.document_id
    assert view.version_no == 1
    assert view.content_sha256 == _HASH_A
    assert view.status == "READY"  # 落库为 VersionStatus.value 字符串
    assert view.version_id is not None


async def test_register_version_duplicate_hash_conflict(doc_service) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="报销制度", source_type="FILE")

    await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )
    # 同文档同哈希重复登记应 409（幂等去重兜底）
    with pytest.raises(DomainError) as exc:
        await doc_service.register_version(
            ctx,
            document_id=doc.document_id,
            version_no=2,
            content_sha256=_HASH_A,
            status=VersionStatus.READY,
        )
    assert exc.value.code == "VERSION_DUPLICATE"


async def test_register_version_same_hash_different_document_allowed(doc_service) -> None:
    """同哈希但不同文档，不触发去重（唯一约束是 document_id + content_sha256）。"""
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    doc_a = await doc_service.create_document(ctx, kb_id=kb_id, title="文档A", source_type="FILE")
    doc_b = await doc_service.create_document(ctx, kb_id=kb_id, title="文档B", source_type="FILE")

    await doc_service.register_version(
        ctx,
        document_id=doc_a.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )
    view = await doc_service.register_version(
        ctx,
        document_id=doc_b.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )
    assert view.document_id == doc_b.document_id


async def test_get_document_returns_view(doc_service) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    created = await doc_service.create_document(
        ctx, kb_id=kb_id, title="报销制度", source_type="FILE"
    )

    got = await doc_service.get_document(ctx, created.document_id)
    assert got.document_id == created.document_id
    assert got.title == "报销制度"
    assert got.kb_id == kb_id


async def test_get_document_cross_workspace_is_forbidden(doc_service) -> None:
    """跨工作区的文档是越权（403），与「同工作区他人的文档 404」区分开。"""
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    created = await doc_service.create_document(
        ctx, kb_id=kb_id, title="私有文档", source_type="FILE"
    )

    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await doc_service.get_document(outsider, created.document_id)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_get_document_missing_returns_404(doc_service) -> None:
    ctx = make_ctx()
    with pytest.raises(DomainError) as exc:
        await doc_service.get_document(ctx, uuid.uuid4())
    assert exc.value.code == "NOT_FOUND"


async def test_list_documents_filters_by_kb(doc_service) -> None:
    kb_a = uuid.uuid4()
    kb_b = uuid.uuid4()
    ctx = make_ctx()

    await doc_service.create_document(ctx, kb_id=kb_a, title="文档A", source_type="FILE")
    await doc_service.create_document(ctx, kb_id=kb_a, title="文档B", source_type="FILE")
    await doc_service.create_document(ctx, kb_id=kb_b, title="他库文档", source_type="FILE")

    items = await doc_service.list_documents(ctx, kb_a)
    titles = {item.title for item in items}
    assert titles == {"文档A", "文档B"}


async def test_register_version_writes_source_record(doc_service) -> None:
    """版本登记应同步写入 sources 来源追溯记录（imported_by = actor_id）。"""
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="报销制度", source_type="FILE")

    view = await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )

    async with doc_service._session_factory() as db:
        result = await db.execute(select(Source).where(Source.version_id == view.version_id))
        source = result.scalar_one_or_none()

    assert source is not None
    assert source.document_id == doc.document_id
    assert source.kb_id == kb_id
    assert source.workspace_id == ws_id
    assert source.imported_by == ctx.actor_id
    assert source.content_sha256 == _HASH_A
    assert source.source_type == "FILE"


async def test_register_version_missing_document_404(doc_service) -> None:
    """登记版本时文档不存在应 404（归属校验）。"""
    ctx = make_ctx()
    with pytest.raises(DomainError) as exc:
        await doc_service.register_version(
            ctx,
            document_id=uuid.uuid4(),
            version_no=1,
            content_sha256=_HASH_A,
            status=VersionStatus.READY,
        )
    assert exc.value.code == "NOT_FOUND"


async def test_list_versions_returns_ordered(doc_service) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="报销制度", source_type="FILE")

    await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=_HASH_A,
        status=VersionStatus.READY,
    )
    await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=2,
        content_sha256="b" * 64,
        status=VersionStatus.READY,
    )

    versions = await doc_service.list_versions(ctx, doc.document_id)
    assert [v.version_no for v in versions] == [1, 2]


async def test_list_versions_missing_document_404(doc_service) -> None:
    ctx = make_ctx()
    with pytest.raises(DomainError) as exc:
        await doc_service.list_versions(ctx, uuid.uuid4())
    assert exc.value.code == "NOT_FOUND"


async def test_delete_document_soft_deletes(doc_service, session_factory) -> None:
    kb_id = uuid.uuid4()
    ctx = make_ctx()
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="待删文档", source_type="FILE")

    await doc_service.delete_document(ctx, doc.document_id)

    # 软删除后普通查询应 404
    with pytest.raises(DomainError) as exc:
        await doc_service.get_document(ctx, doc.document_id)
    assert exc.value.code == "NOT_FOUND"

    # 列表不再包含已删文档
    remaining = await doc_service.list_documents(ctx, kb_id)
    assert remaining == []

    # 但记录仍在（deleted_at 已标记，非物理删除）
    async with session_factory() as db:
        stored = await db.get(Document, doc.document_id)
    assert stored is not None
    assert stored.deleted_at is not None


async def test_delete_document_cross_workspace_403(doc_service) -> None:
    """跨工作区删除他人文档是越权：403，文档原样保留。"""
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title="私有文档", source_type="FILE")

    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await doc_service.delete_document(outsider, doc.document_id)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
