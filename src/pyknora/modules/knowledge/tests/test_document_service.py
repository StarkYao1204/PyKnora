"""DocumentService 文档/版本登记测试（FR-S1-02 第一阶段）。

覆盖：
- create_document：返回 DTO、同库同标题 409、跨库同名放行
- register_version：返回 DTO、同哈希幂等去重 409、status 落库为 .value 字符串

不依赖 A/C/D 端口；哈希由调用方传入（模拟 VersionJudgePort 计算后的结果）。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import VersionStatus
from pyknora.contracts.errors import DomainError

from .conftest import make_ctx

_HASH_A = "a" * 64
_HASH_B = "b" * 64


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
