"""文档归属：普通用户只看得到、检索得到自己上传的文档；管理员看得到全部。

状态码口径：同工作区内访问他人文档一律按「不存在」返回 404；跨工作区 403；
文档已删除或版本被取代的引用（失效）410。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from pyknora.contracts.enums import GrantLevel, Role, VersionStatus, VersionVerdict
from pyknora.contracts.errors import DomainError
from pyknora.contracts.knowledge import SourceRef, VersionRef
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.models import Document, KnowledgeBase
from pyknora.modules.knowledge.scope import KnowledgeScopeAdapter
from pyknora.modules.knowledge.versioning import KnowledgePublisher, KnowledgeVersionJudge
from pyknora.shared.db.transaction import transaction_from

from .conftest import make_ctx

HASH_V1 = "1" * 64
HASH_V2 = "2" * 64


async def _workspace(authz, admin, *users) -> None:
    authz.set_member(admin.workspace_id, admin.actor_id, Role.WORKSPACE_ADMIN)
    for user in users:
        authz.set_member(user.workspace_id, user.actor_id, Role.USER)


def _user(admin, *, role: Role = Role.USER):
    return make_ctx(workspace_id=admin.workspace_id, role=role)


async def test_document_belongs_to_its_uploader(guarded_documents, authz, make_kb) -> None:
    admin = make_ctx()
    user = _user(admin)
    await _workspace(authz, admin, user)
    kb = await make_kb(admin)

    mine = await guarded_documents.create_document(
        user, kb_id=kb.kb_id, title="mine.md", source_type="upload"
    )
    theirs = await guarded_documents.create_document(
        admin, kb_id=kb.kb_id, title="theirs.md", source_type="upload"
    )

    assert mine.owner_user_id == user.actor_id
    assert theirs.owner_user_id == admin.actor_id


async def test_user_sees_only_own_documents(guarded_documents, authz, make_kb) -> None:
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin)

    async def upload(ctx, title):
        return await guarded_documents.create_document(
            ctx, kb_id=kb.kb_id, title=title, source_type="upload"
        )

    async def titles(ctx):
        items = await guarded_documents.list_documents(ctx, kb.kb_id)
        return [item.title for item in items]

    await upload(alice, "a.md")
    b_doc = await upload(bob, "b.md")
    c_doc = await upload(admin, "c.md")

    assert await titles(alice) == ["a.md"]
    assert await titles(bob) == ["b.md"]
    assert sorted(await titles(admin)) == ["a.md", "b.md", "c.md"]

    # 他人的文档：读、删、看版本都按不存在处理。
    with pytest.raises(DomainError) as exc:
        await guarded_documents.get_document(alice, b_doc.document_id)
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404
    with pytest.raises(DomainError) as exc:
        await guarded_documents.delete_document(alice, b_doc.document_id)
    assert exc.value.code == "NOT_FOUND"
    with pytest.raises(DomainError) as exc:
        await guarded_documents.list_versions(alice, b_doc.document_id)
    assert exc.value.code == "NOT_FOUND"
    # 被拒绝的删除没有生效。
    assert (
        await guarded_documents.get_document(bob, b_doc.document_id)
    ).document_id == b_doc.document_id
    assert (
        await guarded_documents.get_document(admin, c_doc.document_id)
    ).document_id == c_doc.document_id


async def test_user_can_update_and_delete_own_document(guarded_documents, authz, make_kb) -> None:
    admin = make_ctx()
    alice = _user(admin)
    await _workspace(authz, admin, alice)
    kb = await make_kb(admin)
    doc = await guarded_documents.create_document(
        alice, kb_id=kb.kb_id, title="mine.md", source_type="upload"
    )

    await guarded_documents.delete_document(alice, doc.document_id)
    assert await guarded_documents.list_documents(alice, kb.kb_id) == []
    with pytest.raises(DomainError) as exc:
        await guarded_documents.get_document(alice, doc.document_id)
    assert exc.value.code == "NOT_FOUND"


async def test_same_title_from_different_users_are_separate_documents(
    guarded_documents, authz, make_kb
) -> None:
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin)

    async def upload(ctx):
        return await guarded_documents.create_document(
            ctx, kb_id=kb.kb_id, title="policy.md", source_type="upload"
        )

    a_doc = await upload(alice)
    b_doc = await upload(bob)
    admin_doc = await upload(admin)
    assert len({a_doc.document_id, b_doc.document_id, admin_doc.document_id}) == 3
    # 各自归属各自的上传者。
    assert {a_doc.owner_user_id, b_doc.owner_user_id, admin_doc.owner_user_id} == {
        alice.actor_id,
        bob.actor_id,
        admin.actor_id,
    }

    # 同一个人重复上传同名文档才是冲突。
    with pytest.raises(DomainError) as exc:
        await upload(alice)
    assert exc.value.code == "DOC_TITLE_CONFLICT" and exc.value.status == 409


async def test_version_numbers_are_allocated_in_order(guarded_documents, authz, make_kb) -> None:
    admin = make_ctx()
    alice = _user(admin)
    await _workspace(authz, admin, alice)
    kb = await make_kb(admin)
    doc = await guarded_documents.create_document(
        alice, kb_id=kb.kb_id, title="mine.md", source_type="upload"
    )

    first = await guarded_documents.register_version(
        alice, document_id=doc.document_id, content_sha256=HASH_V1, status=VersionStatus.QUEUED
    )
    second = await guarded_documents.register_version(
        alice, document_id=doc.document_id, content_sha256=HASH_V2, status=VersionStatus.QUEUED
    )

    assert (first.version_no, second.version_no) == (1, 2)
    with pytest.raises(DomainError) as exc:
        await guarded_documents.register_version(
            alice, document_id=doc.document_id, content_sha256=HASH_V1, status=VersionStatus.QUEUED
        )
    assert exc.value.code == "VERSION_DUPLICATE"


async def test_cannot_register_versions_for_someone_elses_document(
    guarded_documents, authz, make_kb
) -> None:
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin)
    doc = await guarded_documents.create_document(
        alice, kb_id=kb.kb_id, title="mine.md", source_type="upload"
    )

    with pytest.raises(DomainError) as exc:
        await guarded_documents.register_version(
            bob, document_id=doc.document_id, content_sha256=HASH_V2, status=VersionStatus.QUEUED
        )
    assert exc.value.code == "NOT_FOUND"
    # 管理员可以。
    admin_version = await guarded_documents.register_version(
        admin, document_id=doc.document_id, content_sha256=HASH_V2, status=VersionStatus.QUEUED
    )
    assert admin_version.document_id == doc.document_id


async def test_version_judge_recognizes_documents_per_kb_owner(
    doc_service, authz, make_kb, session_factory
) -> None:
    """版本判定按「知识库归属人 + 知识库 + 文件名」：同一个个人库内识别同一文档。"""
    judge = KnowledgeVersionJudge()
    publisher = KnowledgePublisher()
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin, name="alice 的个人库", owner_user_id=alice.actor_id)

    async def judge_for(ctx, content_hash):
        async with session_factory() as db:
            return await judge.judge_version(ctx, kb.kb_id, "policy.md", content_hash, db)

    assert (await judge_for(alice, HASH_V1)).verdict is VersionVerdict.NEW

    a_doc = await doc_service.create_document(
        alice, kb_id=kb.kb_id, title="policy.md", source_type="upload"
    )
    a_v1 = await doc_service.register_version(
        alice, document_id=a_doc.document_id, content_sha256=HASH_V1, status=VersionStatus.QUEUED
    )
    async with session_factory() as db:
        await publisher.activate_version(
            alice,
            VersionRef(
                workspace_id=alice.workspace_id,
                kb_id=kb.kb_id,
                document_id=a_doc.document_id,
                version_id=a_v1.version_id,
            ),
            db,
        )
        await db.commit()

    # 同内容 UNCHANGED，不同内容 CHANGED。
    assert (await judge_for(alice, HASH_V1)).verdict is VersionVerdict.UNCHANGED
    changed = await judge_for(alice, HASH_V2)
    assert changed.verdict is VersionVerdict.CHANGED and changed.document_id == a_doc.document_id
    # 管理员代传到用户库：命中的也是库归属人的文档（生成用户的新版本）。
    admin_changed = await judge_for(admin, HASH_V2)
    assert admin_changed.verdict is VersionVerdict.CHANGED
    assert admin_changed.document_id == a_doc.document_id
    # 另一个库（bob 的个人库）里的同名文件是全新的文档。
    bob_kb = await make_kb(admin, name="bob 的个人库", owner_user_id=bob.actor_id)
    async with session_factory() as db:
        assert (
            await judge.judge_version(bob, bob_kb.kb_id, "policy.md", HASH_V1, db)
        ).verdict is VersionVerdict.NEW


async def _published(doc_service, publisher, session_factory, ctx, kb_id, title, content_hash):
    """以 ctx 的身份建文档并发布一个版本，返回 (document, version)。"""
    doc = await doc_service.create_document(ctx, kb_id=kb_id, title=title, source_type="upload")
    version = await doc_service.register_version(
        ctx, document_id=doc.document_id, content_sha256=content_hash, status=VersionStatus.QUEUED
    )
    async with session_factory() as db:
        await publisher.activate_version(
            ctx,
            VersionRef(
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                document_id=doc.document_id,
                version_id=version.version_id,
            ),
            db,
        )
        await db.commit()
    return doc, version


async def test_active_scope_follows_ownership(doc_service, authz, make_kb, session_factory) -> None:
    """检索的生效版本集合：普通用户只有自己的文档，管理员有全部。"""
    publisher = KnowledgePublisher()
    reader = ContentReaderAdapter(session_factory)
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin)
    _, a_version = await _published(
        doc_service, publisher, session_factory, alice, kb.kb_id, "a.md", HASH_V1
    )
    _, b_version = await _published(
        doc_service, publisher, session_factory, bob, kb.kb_id, "b.md", HASH_V2
    )

    async def active_for(ctx):
        authorized = await authz.require_kbs(ctx, [kb.kb_id], GrantLevel.READ)
        return (await reader.active_scope(authorized)).active_version_ids

    assert await active_for(alice) == {a_version.version_id}
    assert await active_for(bob) == {b_version.version_id}
    assert await active_for(admin) == {a_version.version_id, b_version.version_id}


async def test_get_excerpt_rejects_other_users_documents(
    doc_service, authz, make_kb, session_factory
) -> None:
    publisher = KnowledgePublisher()
    reader = ContentReaderAdapter(session_factory)
    admin = make_ctx()
    alice, bob = _user(admin), _user(admin)
    await _workspace(authz, admin, alice, bob)
    kb = await make_kb(admin)
    a_doc, a_version = await _published(
        doc_service, publisher, session_factory, alice, kb.kb_id, "a.md", HASH_V1
    )

    def ref() -> SourceRef:
        return SourceRef(
            workspace_id=alice.workspace_id,
            kb_id=kb.kb_id,
            document_id=a_doc.document_id,
            version_id=a_version.version_id,
            chunk_id=uuid.uuid4(),
        )

    assert (await reader.get_excerpt(alice, ref())).title == "a.md"
    assert (await reader.get_excerpt(admin, ref())).title == "a.md"
    with pytest.raises(DomainError) as exc:
        await reader.get_excerpt(bob, ref())
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


async def test_legacy_documents_without_owner_are_admin_only(
    doc_service, guarded_documents, authz, make_kb, session_factory
) -> None:
    """归属人上线之前入库的文档归属人为空：只对管理员可见。"""
    admin = make_ctx()
    alice = _user(admin)
    await _workspace(authz, admin, alice)
    kb = await make_kb(admin)
    doc = await doc_service.create_document(
        admin, kb_id=kb.kb_id, title="legacy.md", source_type="upload"
    )
    async with session_factory() as db:
        legacy = await db.get(Document, doc.document_id)
        legacy.owner_user_id = None
        await db.commit()

    assert [item.title for item in await guarded_documents.list_documents(admin, kb.kb_id)] == [
        "legacy.md"
    ]
    assert await guarded_documents.list_documents(alice, kb.kb_id) == []


async def test_knowledge_scope_adapter_returns_existing_kbs_of_the_workspace(
    session_factory,
) -> None:
    scope = KnowledgeScopeAdapter(session_factory)
    workspace, other_workspace = uuid.uuid4(), uuid.uuid4()
    kept, deleted, foreign = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with session_factory.begin() as db:
        db.add_all(
            [
                KnowledgeBase(kb_id=kept, workspace_id=workspace, name="A"),
                KnowledgeBase(
                    kb_id=deleted,
                    workspace_id=workspace,
                    name="B",
                    deleted_at=datetime.now(UTC),
                ),
                KnowledgeBase(kb_id=foreign, workspace_id=other_workspace, name="C"),
            ]
        )

    unknown = uuid.uuid4()
    found = await scope.find_active_kbs(workspace, [kept, deleted, foreign, unknown])
    assert found == [kept]
    assert await scope.find_active_kbs(other_workspace, [kept, foreign]) == [foreign]
    assert await scope.find_active_kbs(workspace, []) == []

    # 鉴权层靠它区分「库不存在（404）」与「库属于别的工作区（403）」。
    assert await scope.find_kb_workspaces([kept, deleted, foreign, unknown]) == {
        kept: workspace,
        foreign: other_workspace,
    }
    assert await scope.find_kb_workspaces([]) == {}

    # 复用外层事务。
    async with session_factory() as db:
        tx = transaction_from(db)
        assert await scope.find_active_kbs(workspace, [kept, foreign], tx) == [kept]
        assert await scope.find_kb_workspaces([kept, foreign], tx) == {
            kept: workspace,
            foreign: other_workspace,
        }


async def test_cross_workspace_document_is_forbidden(guarded_documents, authz, make_kb) -> None:
    """跨工作区的文档是越权（403），与「同工作区内他人的文档按不存在处理（404）」区分开。"""
    admin = make_ctx()
    alice = _user(admin)
    await _workspace(authz, admin, alice)
    other_admin = make_ctx()
    other_user = _user(other_admin)
    await _workspace(authz, other_admin, other_user)
    kb = await make_kb(admin)
    doc = await guarded_documents.create_document(
        alice, kb_id=kb.kb_id, title="mine.md", source_type="upload"
    )

    for action in (
        guarded_documents.get_document(other_user, doc.document_id),
        guarded_documents.list_versions(other_admin, doc.document_id),
        guarded_documents.delete_document(other_admin, doc.document_id),
    ):
        with pytest.raises(DomainError) as exc:
            await action
        assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
    # 别的工作区的管理员没能删掉它。
    assert (
        await guarded_documents.get_document(alice, doc.document_id)
    ).document_id == doc.document_id


async def test_get_excerpt_distinguishes_missing_from_stale(
    doc_service, authz, make_kb, session_factory
) -> None:
    """引用读取的状态码：不存在 404；文档被删或版本被取代（引用失效）410。"""
    publisher = KnowledgePublisher()
    reader = ContentReaderAdapter(session_factory)
    admin = make_ctx()
    alice = _user(admin)
    await _workspace(authz, admin, alice)
    kb = await make_kb(admin)
    a_doc, a_v1 = await _published(
        doc_service, publisher, session_factory, alice, kb.kb_id, "a.md", HASH_V1
    )

    def ref(version_id: uuid.UUID) -> SourceRef:
        return SourceRef(
            workspace_id=alice.workspace_id,
            kb_id=kb.kb_id,
            document_id=a_doc.document_id,
            version_id=version_id,
            chunk_id=uuid.uuid4(),
        )

    assert (await reader.get_excerpt(alice, ref(a_v1.version_id))).title == "a.md"
    # 不存在的版本：404。
    with pytest.raises(DomainError) as exc:
        await reader.get_excerpt(alice, ref(uuid.uuid4()))
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404

    # 登记了新版本但还没发布：旧版本仍是生效版本，照常可读。
    a_v2 = await doc_service.register_version(
        alice, document_id=a_doc.document_id, content_sha256=HASH_V2, status=VersionStatus.QUEUED
    )
    assert (await reader.get_excerpt(alice, ref(a_v1.version_id))).title == "a.md"

    # 新版本发布后，指向旧版本的引用失效：410。
    async with session_factory() as db:
        await publisher.activate_version(
            alice,
            VersionRef(
                workspace_id=alice.workspace_id,
                kb_id=kb.kb_id,
                document_id=a_doc.document_id,
                version_id=a_v2.version_id,
            ),
            db,
        )
        await db.commit()
    with pytest.raises(DomainError) as exc_stale:
        await reader.get_excerpt(alice, ref(a_v1.version_id))
    assert exc_stale.value.code == "VERSION_UNAVAILABLE" and exc_stale.value.status == 410
    assert (await reader.get_excerpt(alice, ref(a_v2.version_id))).title == "a.md"

    # 文档删除后，指向它的引用一律失效：410。
    await doc_service.delete_document(alice, a_doc.document_id)
    with pytest.raises(DomainError) as exc_deleted:
        await reader.get_excerpt(alice, ref(a_v2.version_id))
    assert exc_deleted.value.code == "VERSION_UNAVAILABLE" and exc_deleted.value.status == 410


async def test_every_workspace_member_may_read_and_write_any_knowledge_base(authz, make_kb) -> None:
    """库级权限不再按人授权：工作区内的普通用户对任意库都有 READ / WRITE。"""
    admin = make_ctx()
    user = _user(admin)
    await _workspace(authz, admin, user)
    kb = await make_kb(admin)
    for action in (GrantLevel.READ, GrantLevel.WRITE):
        assert (await authz.require_kbs(user, [kb.kb_id], action)).kb_ids == [kb.kb_id]
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(user, [kb.kb_id], GrantLevel.MANAGE)
    assert exc.value.code == "FORBIDDEN"
