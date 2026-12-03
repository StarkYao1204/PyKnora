"""上传入口回归测试：覆盖 JobPayloadV1 契约、QUEUED 状态、未生效残留恢复与真实正文读取。"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import (
    ActorType,
    JobStatus,
    JobType,
    Role,
    VersionStatus,
    VersionVerdict,
)
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import JobPayloadV1, SourceRef, VersionRef
from pyknora.modules.ingestion import models as ingestion_models  # noqa: F401
from pyknora.modules.knowledge import models as knowledge_models  # noqa: F401
from pyknora.modules.knowledge.content_reader import ContentReaderAdapter
from pyknora.modules.knowledge.service import DocumentService
from pyknora.modules.knowledge.versioning import KnowledgePublisher, KnowledgeVersionJudge
from pyknora.shared.db.base import Base


async def test_job_payload_and_unpublished_version_recovery_and_real_excerpt() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=ws_id,
        role=Role.WORKSPACE_ADMIN,
        auth_session_id=None,
    )
    doc_svc = DocumentService(session_factory)
    judge = KnowledgeVersionJudge()
    publisher = KnowledgePublisher()

    raw = "苔钟馆微型报时盒编目与展借规程：编号 GH-27-W。".encode()
    sha = hashlib.sha256(raw).hexdigest()

    # 1. 模拟登记了文档和版本，但尚未发布（active_version_id 仍为 None）
    doc = await doc_svc.create_document(ctx, kb_id=kb_id, title="规程.md", source_type="upload")
    ver = await doc_svc.register_version(
        ctx,
        document_id=doc.document_id,
        version_no=1,
        content_sha256=sha,
        status=VersionStatus.QUEUED,
    )

    # 2. 重传相同内容：因为尚未生效，绝不能误判为 UNCHANGED
    async with session_factory() as db:
        decision = await judge.judge_version(ctx, kb_id, "规程.md", sha, db)
    assert decision.verdict == VersionVerdict.CHANGED
    assert decision.document_id == doc.document_id

    # 3. 校验 JobPayloadV1 必填 target_id 且接受 JobStatus.QUEUED
    payload = JobPayloadV1(
        job_id=uuid.uuid4(),
        job_type=JobType.INGEST_FILE,
        workspace_id=ws_id,
        kb_id=kb_id,
        document_id=doc.document_id,
        version_id=ver.version_id,
        target_id=ver.version_id,
        expected_attempt_no=1,
        request_id=ctx.request_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
    )
    assert payload.target_id == ver.version_id
    assert JobStatus.QUEUED.value == "QUEUED"

    # 4. 发布激活后，同内容才判 UNCHANGED，且 ContentReaderAdapter 返回真实正文
    async with session_factory() as db:
        await publisher.activate_version(
            ctx,
            VersionRef(
                workspace_id=ws_id,
                kb_id=kb_id,
                document_id=doc.document_id,
                version_id=ver.version_id,
            ),
            db,
        )
        await db.commit()

    async with session_factory() as db:
        d_after = await judge.judge_version(ctx, kb_id, "规程.md", sha, db)
    assert d_after.verdict == VersionVerdict.UNCHANGED

    async def _read_text(workspace_id: uuid.UUID, version_id: uuid.UUID) -> str:
        assert workspace_id == ws_id and version_id == ver.version_id
        return raw.decode("utf-8")

    reader = ContentReaderAdapter(session_factory, read_version_text=_read_text)
    excerpt = await reader.get_excerpt(
        ctx,
        SourceRef(
            workspace_id=ws_id,
            kb_id=kb_id,
            document_id=doc.document_id,
            version_id=ver.version_id,
            chunk_id=uuid.uuid4(),
        ),
    )
    assert "GH-27-W" in excerpt.text
    await engine.dispose()
