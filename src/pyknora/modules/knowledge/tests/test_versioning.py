"""VersionJudgePort 与 PublishPort 实现单测（FR-S1-02 / FR-S1-03）。"""

from __future__ import annotations

import uuid

from pyknora.contracts.enums import VersionStatus, VersionVerdict
from pyknora.contracts.knowledge import PublishPort, VersionJudgePort, VersionRef
from pyknora.modules.knowledge.versioning import KnowledgePublisher, KnowledgeVersionJudge

from .conftest import make_ctx

_HASH_V1 = "1" * 64
_HASH_V2 = "2" * 64


async def test_version_judge_and_publisher_lifecycle(session_factory, doc_service) -> None:
    judge = KnowledgeVersionJudge()
    publisher = KnowledgePublisher()
    assert isinstance(judge, VersionJudgePort)
    assert isinstance(publisher, PublishPort)

    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)

    # 1. 首次导入：判定 NEW
    async with session_factory() as db:
        d1 = await judge.judge_version(ctx, kb_id, "travel_policy.md", _HASH_V1, db)
    assert d1.verdict == VersionVerdict.NEW
    assert d1.document_id is None

    # 创建文档与 v1，并发布激活 v1
    doc = await doc_service.create_document(
        ctx, kb_id=kb_id, title="travel_policy.md", source_type="upload"
    )
    v1 = await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=_HASH_V1,
        status=VersionStatus.QUEUED,
    )
    async with session_factory() as db:
        ack = await publisher.activate_version(
            ctx,
            VersionRef(
                workspace_id=ws_id,
                kb_id=kb_id,
                document_id=doc.document_id,
                version_id=v1.version_id,
            ),
            db,
        )
        await db.commit()
    assert ack.ok is True

    # 2. 同内容重复导入：判定 UNCHANGED
    async with session_factory() as db:
        d2 = await judge.judge_version(ctx, kb_id, "travel_policy.md", _HASH_V1, db)
    assert d2.verdict == VersionVerdict.UNCHANGED
    assert d2.document_id == doc.document_id
    assert d2.version_id == v1.version_id

    # 3. 内容变更导入：判定 CHANGED
    async with session_factory() as db:
        d3 = await judge.judge_version(ctx, kb_id, "travel_policy.md", _HASH_V2, db)
    assert d3.verdict == VersionVerdict.CHANGED
    assert d3.document_id == doc.document_id
    assert d3.version_id == v1.version_id

    # 登记 v2 并发布切换，active_version_id 切换至 v2
    v2 = await doc_service.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=2,
        content_sha256=_HASH_V2,
        status=VersionStatus.QUEUED,
    )
    async with session_factory() as db:
        await publisher.activate_version(
            ctx,
            VersionRef(
                workspace_id=ws_id,
                kb_id=kb_id,
                document_id=doc.document_id,
                version_id=v2.version_id,
            ),
            db,
        )
        await db.commit()

    updated_doc = await doc_service.get_document(ctx, doc.document_id)
    assert updated_doc.active_version_id == v2.version_id

    # 4. 历史版本晚到（或重放）：只把自己置 READY，不把生效指针拨回旧版本
    async with session_factory() as db:
        await publisher.activate_version(
            ctx,
            VersionRef(
                workspace_id=ws_id,
                kb_id=kb_id,
                document_id=doc.document_id,
                version_id=v1.version_id,
            ),
            db,
        )
        await db.commit()
    final_doc = await doc_service.get_document(ctx, doc.document_id)
    assert final_doc.active_version_id == v2.version_id
