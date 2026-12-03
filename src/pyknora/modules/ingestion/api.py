"""文档上传与入库 HTTP 路由（FR-S1-02 / FR-S1-03）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
支持在 Swagger UI 直接上传 TXT/MD 文件：
1. ``AuthzPort.require_kbs(WRITE)`` 鉴权；
2. 计算 SHA-256 并经 ``VersionJudgePort`` 判定 ``NEW / UNCHANGED / CHANGED``；
3. ``UNCHANGED`` 直接幂等返回，不建新版、不重索引；
4. ``NEW / CHANGED`` 登记版本与原文字节，触发 ``IngestionRuntime`` 执行解析/切片/嵌入/索引写入。
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict

from pyknora.contracts.enums import GrantLevel, JobStatus, JobType, VersionStatus, VersionVerdict
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.models import IngestJob, SourceBlob
from pyknora.shared.web.dependencies import current_context, get_authz, require_csrf

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ingestion"])

_ALLOWED_SUFFIXES = (".txt", ".md")


class UploadIngestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: str
    document_id: uuid.UUID
    version_id: uuid.UUID
    content_sha256: str
    job_status: str
    indexed_chunks: int
    reason: str | None = None


@router.post(
    "/knowledge-bases/{kb_id}/documents/upload",
    response_model=UploadIngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def upload_and_ingest_document(
    kb_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
    file: UploadFile = File(...),
) -> UploadIngestResponse:
    await authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)

    filename = (file.filename or "untitled.txt").strip()
    if not filename.lower().endswith(_ALLOWED_SUFFIXES):
        raise DomainError(
            "UNSUPPORTED_FILE_TYPE", "第一阶段仅支持上传 .txt 或 .md 文件。", status_code=400
        )

    raw = await file.read()
    if not raw:
        raise DomainError("EMPTY_FILE", "上传文件不能为空。", status_code=400)

    content_sha256 = hashlib.sha256(raw).hexdigest()
    container = request.app.state.container

    async with container.session_factory() as db:
        decision = await container.version_judge.judge_version(
            ctx, kb_id, filename, content_sha256, db
        )

    if (
        decision.verdict == VersionVerdict.UNCHANGED
        and decision.document_id
        and decision.version_id
    ):
        return UploadIngestResponse(
            verdict=decision.verdict.value,
            document_id=decision.document_id,
            version_id=decision.version_id,
            content_sha256=content_sha256,
            job_status="SKIPPED",
            indexed_chunks=0,
            reason="内容与当前生效版本一致，幂等跳过。",
        )

    if decision.document_id is None:
        doc = await container.documents.create_document(
            ctx, kb_id=kb_id, title=filename, source_type="upload"
        )
        document_id = doc.document_id
        version_no = 1
        existing_versions = []
    else:
        document_id = decision.document_id
        existing_versions = await container.documents.list_versions(ctx, document_id)
        version_no = (max((v.version_no for v in existing_versions), default=0)) + 1

    # 若之前同哈希版本登记过但未发布生效，直接复用该版本恢复入库，避免卡死。
    reused = next((v for v in existing_versions if v.content_sha256 == content_sha256), None)
    if reused is not None:
        version = reused
    else:
        version = await container.documents.register_version(
            ctx,
            document_id=document_id,
            version_no=version_no,
            content_sha256=content_sha256,
            status=VersionStatus.QUEUED,
        )

    # 确保知识库已有生效索引代次（无则自动初始化默认 G1）。
    await container.ensure_default_generation(ctx, kb_id)

    job_id = uuid.uuid4()
    payload = JobPayloadV1(
        job_id=job_id,
        job_type=JobType.INGEST_FILE,
        workspace_id=ctx.workspace_id,
        kb_id=kb_id,
        document_id=document_id,
        version_id=version.version_id,
        target_id=version.version_id,
        expected_attempt_no=1,
        request_id=ctx.request_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
    )

    async with container.session_factory() as db:
        if await db.get(SourceBlob, version.version_id) is None:
            db.add(
                SourceBlob(
                    version_id=version.version_id,
                    workspace_id=ctx.workspace_id,
                    kb_id=kb_id,
                    document_id=document_id,
                    content=raw,
                    content_sha256=content_sha256,
                )
            )
        db.add(
            IngestJob(
                job_id=job_id,
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                job_type=JobType.INGEST_FILE.value,
                status=JobStatus.QUEUED.value,
                expected_attempt_no=1,
                idempotency_key=f"upload:{ctx.workspace_id}:{version.version_id}:{job_id}",
                payload=payload.model_dump(mode="json"),
                target_id=version.version_id,
            )
        )
        await db.commit()

    outcome = await container.ingestion.run(payload)
    return UploadIngestResponse(
        verdict=decision.verdict.value,
        document_id=document_id,
        version_id=version.version_id,
        content_sha256=content_sha256,
        job_status=outcome.status.value,
        indexed_chunks=outcome.written,
        reason=outcome.reason,
    )
