"""知识库删除与库级权限：仅管理员可改库、删库；用户可往任意库里上传。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import JobType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService

from .conftest import make_ctx


def _members(authz, workspace_id: uuid.UUID, admin, *users) -> None:
    authz.set_member(workspace_id, admin.actor_id, Role.WORKSPACE_ADMIN)
    for user in users:
        authz.set_member(workspace_id, user.actor_id, Role.USER)


async def test_delete_empty_kb_succeeds_and_hides_from_list(service, authz, make_kb) -> None:
    admin = make_ctx()
    _members(authz, admin.workspace_id, admin)
    kb = await make_kb(admin, name="待删空库")

    ack = await service.delete_knowledge_base(admin, kb.kb_id)
    assert ack.ok is True
    assert await service.list_knowledge_bases(admin) == []
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(admin, kb.kb_id)
    assert exc.value.code == "NOT_FOUND"


async def test_delete_non_empty_kb_requires_confirm_and_cascades_docs(
    service, guarded_documents, authz, make_kb
) -> None:
    admin = make_ctx()
    _members(authz, admin.workspace_id, admin)
    kb = await make_kb(admin, name="非空知识库")
    doc = await guarded_documents.create_document(
        admin, kb_id=kb.kb_id, title="制度.md", source_type="upload"
    )

    # 未传 confirm=True 必须触发二次确认拦截（409，而不是落进 400 的兜底）
    with pytest.raises(DomainError) as exc:
        await service.delete_knowledge_base(admin, kb.kb_id, confirm=False)
    assert exc.value.code == "CONFIRMATION_REQUIRED" and exc.value.status == 409
    assert (await service.get_knowledge_base(admin, kb.kb_id)).kb_id == kb.kb_id

    ack = await service.delete_knowledge_base(admin, kb.kb_id, confirm=True)
    assert ack.ok is True
    assert await guarded_documents.list_documents(admin, kb.kb_id) == []
    with pytest.raises(DomainError) as exc2:
        await guarded_documents.get_document(admin, doc.document_id)
    assert exc2.value.code == "NOT_FOUND"


async def test_deleting_kb_cascades_documents_of_every_owner(
    service, guarded_documents, authz, make_kb
) -> None:
    """删库会软删库里的全部文档，不论是谁上传的。"""
    admin = make_ctx()
    user = make_ctx(workspace_id=admin.workspace_id, role=Role.USER)
    _members(authz, admin.workspace_id, admin, user)
    kb = await make_kb(admin, name="共享库")
    mine = await guarded_documents.create_document(
        user, kb_id=kb.kb_id, title="用户的.md", source_type="upload"
    )
    theirs = await guarded_documents.create_document(
        admin, kb_id=kb.kb_id, title="管理员的.md", source_type="upload"
    )

    await service.delete_knowledge_base(admin, kb.kb_id, confirm=True)

    for ctx, document in ((user, mine), (admin, theirs)):
        with pytest.raises(DomainError) as exc:
            await guarded_documents.get_document(ctx, document.document_id)
        assert exc.value.code == "NOT_FOUND"


async def test_user_cannot_delete_or_rename_kb_but_can_upload(
    service, guarded_documents, authz, make_kb
) -> None:
    admin = make_ctx()
    user = make_ctx(workspace_id=admin.workspace_id, role=Role.USER)
    _members(authz, admin.workspace_id, admin, user)
    kb = await make_kb(admin, name="受控库")

    # 删库需要 MANAGE：普通用户 → 403，库还在。
    with pytest.raises(DomainError) as exc:
        await service.delete_knowledge_base(user, kb.kb_id, confirm=True)
    assert exc.value.code == "FORBIDDEN"
    with pytest.raises(DomainError) as exc2:
        await service.update_knowledge_base(user, kb.kb_id, name="被改名")
    assert exc2.value.code == "FORBIDDEN"
    assert (await service.get_knowledge_base(admin, kb.kb_id)).name == "受控库"

    # 上传只需要 WRITE：普通用户可以往工作区任意库里上传。
    document = await guarded_documents.create_document(
        user, kb_id=kb.kb_id, title="合法上传.md", source_type="upload"
    )
    assert document.owner_user_id == user.actor_id
    assert (await service.get_knowledge_base(user, kb.kb_id)).kb_id == kb.kb_id


async def test_unknown_knowledge_base_reads_as_not_found(service, authz) -> None:
    """库不存在：鉴权层直接按 404 处理。"""
    admin = make_ctx()
    _members(authz, admin.workspace_id, admin)
    with pytest.raises(DomainError) as exc:
        await service.delete_knowledge_base(admin, uuid.uuid4(), confirm=True)
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


class _RecordingMaintenance:
    """记录清理任务的登记与投递；载荷造一个最小合法形状。"""

    def __init__(self) -> None:
        self.scheduled: list[tuple[str, uuid.UUID, uuid.UUID | None]] = []
        self.dispatched: list[JobPayloadV1] = []

    def _payload(self, ctx, job_type: JobType, kb_id, document_id) -> JobPayloadV1:
        return JobPayloadV1(
            job_type=job_type,
            workspace_id=ctx.workspace_id,
            job_id=uuid.uuid4(),
            request_id=ctx.request_id,
            actor_id=ctx.actor_id,
            actor_type=ctx.actor_type,
            expected_attempt_no=1,
            target_id=document_id or kb_id,
            kb_id=kb_id,
            document_id=document_id,
        )

    async def schedule_document_cleanup(self, ctx, kb_id, document_id, tx=None):
        self.scheduled.append(("document", kb_id, document_id))
        return self._payload(ctx, JobType.CLEANUP_DOCUMENT, kb_id, document_id)

    async def schedule_kb_cleanup(self, ctx, kb_id, tx=None):
        self.scheduled.append(("kb", kb_id, None))
        return self._payload(ctx, JobType.CLEANUP_KB, kb_id, None)

    async def dispatch(self, payload: JobPayloadV1) -> None:
        self.dispatched.append(payload)


async def test_delete_document_registers_and_dispatches_cleanup(
    session_factory, authz, make_kb
) -> None:
    admin = make_ctx()
    _members(authz, admin.workspace_id, admin)
    maintenance = _RecordingMaintenance()
    documents = DocumentService(session_factory, authz, maintenance=maintenance)
    kb = await make_kb(admin, name="清理文档")
    doc = await documents.create_document(
        admin, kb_id=kb.kb_id, title="待删.md", source_type="upload"
    )

    await documents.delete_document(admin, doc.document_id)

    assert maintenance.scheduled == [("document", kb.kb_id, doc.document_id)]
    assert [item.job_type for item in maintenance.dispatched] == [JobType.CLEANUP_DOCUMENT]
    assert maintenance.dispatched[0].document_id == doc.document_id


async def test_delete_kb_registers_and_dispatches_cleanup(session_factory, authz, make_kb) -> None:
    admin = make_ctx()
    _members(authz, admin.workspace_id, admin)
    maintenance = _RecordingMaintenance()
    service = KnowledgeService(session_factory, authz, maintenance=maintenance)
    documents = DocumentService(session_factory, authz)
    kb = await make_kb(admin, name="清理知识库")
    await documents.create_document(
        admin, kb_id=kb.kb_id, title="随库删除.md", source_type="upload"
    )

    await service.delete_knowledge_base(admin, kb.kb_id, confirm=True)

    assert maintenance.scheduled == [("kb", kb.kb_id, None)]
    assert [item.job_type for item in maintenance.dispatched] == [JobType.CLEANUP_KB]
    assert maintenance.dispatched[0].kb_id == kb.kb_id
