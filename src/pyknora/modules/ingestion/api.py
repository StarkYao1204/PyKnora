"""文档上传（异步受理）与任务状态查询。

链路：鉴权 → 后缀校验 → 分块读取（超限 413）→ 哈希 → 版本判定 →
      登记文档/版本 → 落 blob+job（单事务）→ 投递队列 → 202。

与旧版的三个差别：
1. 返回 202 而不是 201：任务只是**已受理**，正文解析发生在 Worker 里。
2. 大小限制提前到读取阶段：旧版把整个文件读进内存后才在 parser 里判超限，
   30MB 限制形同虚设，且超限返回 400 而不是 413。
3. 幂等命中不再返回 201+SKIPPED，而是 202 + job_id=None + SKIPPED（组长裁决）。
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile, status

from pyknora.contracts.enums import GrantLevel, JobStatus, JobType, VersionStatus, VersionVerdict
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.ingestion import JobStatusView, UploadAcceptedResponse
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.jobs import load_job
from pyknora.modules.ingestion.models import IngestJob, SourceBlob
from pyknora.modules.ingestion.queue import resolve_queue
from pyknora.shared.web.dependencies import current_context, get_authz, require_csrf
from pyknora.shared.web.errors import not_found

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ingestion"])

# 支持的文件后缀；与 parsing.detect_format 的嗅探结果互为兜底：
# 后缀挡住明显的误传（.exe），嗅探挡住改名文件（.txt 里装 PDF）。
_ALLOWED_SUFFIXES = (".txt", ".md", ".pdf", ".docx", ".html", ".htm")

# 分块读取大小：1MB。在「系统调用次数」与「单次内存峰值」之间取平衡，
# 30MB 文件只需 30 次读，峰值内存 1MB 而不是 30MB。
_READ_BLOCK = 1 << 20


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    """分块读取并累计字节数，超限立即抛 413，不把超大文件读进内存。

    这是「30MB 限制前置」的核心：只要累计超过上限就中断，剩余内容根本不会被读。
    """
    blocks: list[bytes] = []
    total = 0
    while True:
        block = await file.read(_READ_BLOCK)
        if not block:
            break
        total += len(block)
        if total > limit:
            # 错误码自带 413 映射（contracts/errors.py 的 ERROR_HTTP_STATUS）。
            raise DomainError(
                ErrorCode.FILE_TOO_LARGE,
                f"文件超过上限：允许 {limit} 字节（30MB），已读 {total} 字节仍未结束。",
            )
        blocks.append(block)
    return b"".join(blocks)


@router.post(
    "/knowledge-bases/{kb_id}/documents/upload",
    response_model=UploadAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_csrf)],
)
async def upload_and_ingest_document(
    kb_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
    file: UploadFile = File(...),
) -> UploadAcceptedResponse:
    """受理一次上传：落库 + 投递，立刻返回 202。"""
    await authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)

    filename = (file.filename or "untitled.txt").strip()
    if not filename.lower().endswith(_ALLOWED_SUFFIXES):
        raise DomainError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            f"不支持的文件类型：{filename}。仅支持 {'/'.join(_ALLOWED_SUFFIXES)}。",
        )

    container = request.app.state.container
    raw = await _read_limited(file, container.settings.max_upload_bytes)
    if not raw:
        raise DomainError(ErrorCode.INVALID_REQUEST, "上传文件内容为空（0 字节）。")

    content_sha256 = hashlib.sha256(raw).hexdigest()

    # ── 版本判定：独立短事务。判完立刻释放连接，不把判定锁进后续写入事务。 ──
    async with container.session_factory() as db:
        decision = await container.version_judge.judge_version(
            ctx, kb_id, filename, content_sha256, db
        )

    if (
        decision.verdict == VersionVerdict.UNCHANGED
        and decision.document_id
        and decision.version_id
    ):
        # 幂等命中：内容与生效版本一致，不建 job、不投递（组长裁决的语义）。
        return UploadAcceptedResponse(
            job_id=None,
            verdict=VersionVerdict.UNCHANGED.value,
            document_id=decision.document_id,
            version_id=decision.version_id,
            content_sha256=content_sha256,
            job_status="SKIPPED",
        )

    # ── 登记文档与版本：走知识模块的 service（不在 A 的目录，无法并入下面的事务）──
    if decision.document_id is None:
        doc = await container.documents.create_document(
            ctx, kb_id=kb_id, title=filename, source_type="upload"
        )
        document_id = doc.document_id
        version_no = 1
        existing_versions: list = []
    else:
        document_id = decision.document_id
        existing_versions = await container.documents.list_versions(ctx, document_id)
        version_no = max((v.version_no for v in existing_versions), default=0) + 1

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

    # 确保知识库已有生效索引代次：Worker 的 EMBED 阶段要靠它写索引。
    # 组长合入时会给它加 db 参数以并入下方事务；当前签名先原样调用。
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

    # ── A 自有数据（原文字节 + 任务）收敛进同一个事务 ──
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
                # 每次上传都是新 job，带 job_id 天然唯一；带 version_id 便于按版本反查。
                idempotency_key=f"upload:{ctx.workspace_id}:{version.version_id}:{job_id}",
                payload=payload.model_dump(mode="json"),
                target_id=version.version_id,
            )
        )
        await db.commit()

    # 投递：容器未接线时 resolve_queue 退回 InlineQueue（进程内执行）。
    await resolve_queue(container).enqueue(payload)

    return UploadAcceptedResponse(
        job_id=job_id,
        verdict=decision.verdict.value,
        document_id=document_id,
        version_id=version.version_id,
        content_sha256=content_sha256,
        job_status="QUEUED",
    )


@router.get("/ingestion-jobs/{job_id}", response_model=JobStatusView)
async def get_ingestion_job(
    job_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> JobStatusView:
    """查询入库任务状态与当前阶段（与 devtools 客户端、手册统一的路由名）。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        snapshot = await load_job(db, job_id=job_id, workspace_id=ctx.workspace_id)
    if snapshot is None:
        raise not_found("任务不存在。")
    # 必须先查库才知道 kb_id，因此鉴权放在查询之后；跨租户在上一步已查不到。
    if snapshot.kb_id is not None:
        await authz.require_kbs(ctx, [snapshot.kb_id], GrantLevel.READ)
    return snapshot.view
