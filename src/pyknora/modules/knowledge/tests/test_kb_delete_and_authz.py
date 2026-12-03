"""知识库安全级联删除与 DocumentService 权限校验测试（FR-S1-01 / FR-S1-04）。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService

from .conftest import make_ctx


async def test_delete_empty_kb_succeeds_and_hides_from_list(service, authz) -> None:
    ws_id = uuid.uuid4()
    admin = make_ctx(workspace_id=ws_id, role=Role.WORKSPACE_ADMIN)
    authz.set_member(ws_id, admin.actor_id, Role.WORKSPACE_ADMIN)
    kb = await service.create_knowledge_base(admin, name="待删空库")

    ack = await service.delete_knowledge_base(admin, kb.kb_id)
    assert ack.ok is True
    assert await service.list_knowledge_bases(admin) == []
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(admin, kb.kb_id)
    assert exc.value.code == "NOT_FOUND"


async def test_delete_non_empty_kb_requires_confirm_and_cascades_docs(
    session_factory, authz
) -> None:
    ws_id = uuid.uuid4()
    admin = make_ctx(workspace_id=ws_id, role=Role.WORKSPACE_ADMIN)
    authz.set_member(ws_id, admin.actor_id, Role.WORKSPACE_ADMIN)

    cleaned: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def on_deleted(workspace_id: uuid.UUID, kb_id: uuid.UUID, db) -> None:
        del db
        cleaned.append((workspace_id, kb_id))

    kb_svc = KnowledgeService(session_factory, authz, on_kb_deleted=on_deleted)
    doc_svc = DocumentService(session_factory, authz)

    kb = await kb_svc.create_knowledge_base(admin, name="非空知识库")
    doc = await doc_svc.create_document(
        admin, kb_id=kb.kb_id, title="制度.md", source_type="upload"
    )

    # 未传 confirm=True 必须触发二次确认拦截
    with pytest.raises(DomainError) as exc:
        await kb_svc.delete_knowledge_base(admin, kb.kb_id, confirm=False)
    assert exc.value.code == "KB_DELETE_CONFIRM_REQUIRED"
    assert cleaned == []

    # 传入 confirm=True 后级联软删文档并触发清理回调
    ack = await kb_svc.delete_knowledge_base(admin, kb.kb_id, confirm=True)
    assert ack.ok is True
    assert cleaned == [(ws_id, kb.kb_id)]
    assert await doc_svc.list_documents(admin, kb.kb_id) == []
    with pytest.raises(DomainError) as exc2:
        await doc_svc.get_document(admin, doc.document_id)
    assert exc2.value.code == "NOT_FOUND"


async def test_contributor_without_manage_cannot_delete_kb_and_reader_cannot_write_doc(
    session_factory, authz
) -> None:
    ws_id = uuid.uuid4()
    admin = make_ctx(workspace_id=ws_id, role=Role.WORKSPACE_ADMIN)
    contributor = make_ctx(workspace_id=ws_id, role=Role.CONTRIBUTOR)
    reader = make_ctx(workspace_id=ws_id, role=Role.KNOWLEDGE_USER)
    authz.set_member(ws_id, admin.actor_id, Role.WORKSPACE_ADMIN)
    authz.set_member(ws_id, contributor.actor_id, Role.CONTRIBUTOR)
    authz.set_member(ws_id, reader.actor_id, Role.KNOWLEDGE_USER)

    kb_svc = KnowledgeService(session_factory, authz)
    doc_svc = DocumentService(session_factory, authz)

    kb = await kb_svc.create_knowledge_base(admin, name="受控库")
    authz.set_grant(ws_id, kb.kb_id, contributor.actor_id, GrantLevel.WRITE)
    authz.set_grant(ws_id, kb.kb_id, reader.actor_id, GrantLevel.READ)

    # contributor 仅有 WRITE，删除知识库需 MANAGE → 403
    with pytest.raises(DomainError) as exc:
        await kb_svc.delete_knowledge_base(contributor, kb.kb_id, confirm=True)
    assert exc.value.code == "FORBIDDEN"

    # reader 仅有 READ，创建文档需 WRITE → 403
    with pytest.raises(DomainError) as exc2:
        await doc_svc.create_document(
            reader, kb_id=kb.kb_id, title="非法写入.md", source_type="upload"
        )
    assert exc2.value.code == "FORBIDDEN"

    # reader 读取文档列表放行
    assert await doc_svc.list_documents(reader, kb.kb_id) == []
