"""文档上传（异步受理）与任务状态查询。

链路：鉴权 → 后缀校验 → 分块读取（超限 413）→ 哈希 → 版本判定 →
      登记文档/版本 → 落 blob+job（单事务）→ 投递队列 → 201。

状态码：
- 201：新任务已受理，正文解析在 Worker 里做，前端凭 job_id 轮询任务详情。
- 200：幂等命中，内容与某个已入库版本一致（生效或历史），不建任务
  （job_id 为 None，job_status 为 SKIPPED）。
- 503：任务队列不可用（可重试）。任务与版本都已登记但没能入队，这里把两者置为
  FAILED，不让它们永远停在 QUEUED。
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, update

from pyknora.contracts.enums import (
    GrantLevel,
    IngestStage,
    JobStatus,
    JobType,
    VersionStatus,
    VersionVerdict,
)
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.ingestion import JobStatusView, UploadAcceptedResponse
from pyknora.contracts.knowledge import JobPayloadV1, VersionDecision, VersionRef
from pyknora.modules.ingestion.jobs import load_job, load_open_job
from pyknora.modules.ingestion.models import IngestJob, JobAttempt, SourceBlob
from pyknora.modules.ingestion.parsing import is_legacy_doc
from pyknora.modules.ingestion.queue import resolve_queue
from pyknora.shared.web.dependencies import current_context, get_authz, require_csrf
from pyknora.shared.web.errors import not_found

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ingestion"])

# 支持的文件后缀；与 parsing.detect_format 的嗅探结果互为兜底：
# 后缀挡住明显的误传（.exe），嗅探挡住改名文件（.txt 里装 PDF）。
_ALLOWED_SUFFIXES = (
    ".txt",
    ".md",
    ".pdf",
    ".docx",
    ".html",
    ".htm",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
)

# 分块读取大小：1MB。在「系统调用次数」与「单次内存峰值」之间取平衡，
# 30MB 文件只需 30 次读，峰值内存 1MB 而不是 30MB。
_READ_BLOCK = 1 << 20

# 文档标题列宽（documents.title 为 VARCHAR(255)）。
_MAX_TITLE_CHARS = 255


def _upload_title(filename: str | None) -> str:
    """上传文件名 → 文档标题：只取文件名部分，去掉不可见字符。

    标题是版本判定的键，也是给用户看的名字。客户端可能把整段路径或控制字符放进
    filename，这里统一清掉；超长文件名在受理入口直接拒绝，而不是落库时才报错。
    """
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    return name or "untitled.txt"


async def _open_job(container: Any, ctx: AuthContext, version_id: uuid.UUID) -> IngestJob | None:
    """该版本仍在排队或执行中的入库任务。"""
    async with container.session_factory() as db:
        return await load_open_job(db, workspace_id=ctx.workspace_id, version_id=version_id)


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


async def _mark_job_failed(
    container: Any, ctx: AuthContext, payload: JobPayloadV1, reason: str
) -> None:
    """投递失败：任务没进队列，登记一条失败并把任务与版本都置为 FAILED。

    与 Worker 的失败补记不同——这里用 ORM 而不是 ``PostgresJobControl.record_failure``：
    本函数只在 API 进程里跑，且单测用的是 sqlite，SQL 方言必须保持中立。
    版本没有进入 Worker，必须同步置 FAILED，否则会永远停在 QUEUED（前端显示「解析中」）。
    """
    async with container.session_factory() as db:
        await db.execute(
            update(IngestJob)
            .where(
                IngestJob.job_id == payload.job_id,
                IngestJob.workspace_id == payload.workspace_id,
            )
            .values(status=JobStatus.FAILED.value, updated_at=func.now())
        )
        db.add(
            JobAttempt(
                attempt_id=uuid.uuid4(),
                job_id=payload.job_id,
                workspace_id=payload.workspace_id,
                attempt_no=payload.expected_attempt_no,
                status=JobStatus.FAILED.value,
                current_stage=IngestStage.QUEUED.value,
                failure={"reason": reason, "error_class": ErrorCode.QUEUE_UNAVAILABLE.value},
                started_at=func.now(),
                finished_at=func.now(),
            )
        )
        # 入库任务必有 version_id；清理/迁移类载荷可能没有，按存在才回写版本状态。
        if payload.kb_id and payload.document_id and payload.version_id:
            await container.version_status.mark_failed(
                ctx,
                VersionRef(
                    workspace_id=payload.workspace_id,
                    kb_id=payload.kb_id,
                    document_id=payload.document_id,
                    version_id=payload.version_id,
                ),
                db,
            )
        await db.commit()


@router.post(
    "/knowledge-bases/{kb_id}/documents/upload",
    response_model=UploadAcceptedResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def upload_and_ingest_document(
    kb_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
    file: UploadFile = File(...),
    document_id: Annotated[uuid.UUID | None, Form()] = None,
) -> UploadAcceptedResponse | JSONResponse:
    """受理一次上传：落库 + 投递，立刻返回 201。

    传 ``document_id`` 表示「上传新版本」：服务端校验文档归属后追加版本；
    不传则按「库归属人 + 文件名」自动匹配同名文档。
    """
    return await _accept_upload(
        request, ctx, authz, kb_id=kb_id, file=file, document_id=document_id
    )


@router.post(
    "/documents/upload",
    response_model=UploadAcceptedResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
async def upload_personal_document(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
    file: UploadFile = File(...),
    document_id: Annotated[uuid.UUID | None, Form()] = None,
) -> UploadAcceptedResponse | JSONResponse:
    """上传到当前用户的个人知识库；首次上传自动创建。"""
    container = request.app.state.container
    personal = await container.knowledge.ensure_personal_kb(ctx)
    return await _accept_upload(
        request, ctx, authz, kb_id=personal.kb_id, file=file, document_id=document_id
    )


async def _accept_upload(
    request: Request,
    ctx: AuthContext,
    authz: AuthzPort,
    *,
    kb_id: uuid.UUID,
    file: UploadFile,
    document_id: uuid.UUID | None,
) -> UploadAcceptedResponse | JSONResponse:
    """上传受理主体：路径路由与个人库路由共用。"""
    await authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)

    filename = _upload_title(file.filename)
    if len(filename) > _MAX_TITLE_CHARS:
        raise DomainError(
            ErrorCode.INVALID_REQUEST,
            f"文件名过长：最多 {_MAX_TITLE_CHARS} 个字符，请重命名后重新上传。",
        )
    lower_name = filename.lower()
    if lower_name.endswith(".doc"):
        # 老 Word 二进制格式：解析链不接，按 415 明确提示另存。
        raise DomainError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            "暂不支持 .doc 格式：请另存为 .docx 后重新上传。",
        )
    if not lower_name.endswith(_ALLOWED_SUFFIXES):
        raise DomainError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            f"不支持的文件类型：{filename}。仅支持 {'/'.join(_ALLOWED_SUFFIXES)}。",
        )

    container = request.app.state.container
    raw = await _read_limited(file, container.settings.max_upload_bytes)
    if not raw:
        raise DomainError(ErrorCode.INVALID_REQUEST, "上传文件内容为空（0 字节）。")
    if is_legacy_doc(raw):
        # 改名绕过后缀的情况：按魔数二次拦截。
        raise DomainError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            "暂不支持 .doc 格式：请另存为 .docx 后重新上传。",
        )

    content_sha256 = hashlib.sha256(raw).hexdigest()

    # ── 版本判定：独立短事务。判完立刻释放连接，不把判定锁进后续写入事务。 ──
    if document_id is not None:
        # 显式上传新版本：校验文档属于该库且当前用户可见（普通用户仅本人文件）。
        doc = await container.documents.get_document(ctx, document_id)
        if doc.kb_id != kb_id:
            raise not_found("文档不存在。")
        versions = await container.documents.list_versions(ctx, document_id)
        active = next((item for item in versions if item.is_active), None)
        if active is not None and active.content_sha256 == content_sha256:
            body = UploadAcceptedResponse(
                job_id=None,
                verdict=VersionVerdict.UNCHANGED.value,
                document_id=document_id,
                version_id=active.version_id,
                content_sha256=content_sha256,
                job_status="SKIPPED",
                version_no=active.version_no,
                is_new_version=False,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK, content=body.model_dump(mode="json")
            )
        decision = VersionDecision(
            verdict=VersionVerdict.CHANGED,
            document_id=document_id,
            version_id=active.version_id if active is not None else None,
            content_sha256=content_sha256,
        )
    else:
        async with container.session_factory() as db:
            decision = await container.version_judge.judge_version(
                ctx, kb_id, filename, content_sha256, db
            )

    if (
        decision.verdict == VersionVerdict.UNCHANGED
        and decision.document_id
        and decision.version_id
    ):
        # 幂等命中：内容与生效版本一致，不建 job、不投递。
        body = UploadAcceptedResponse(
            job_id=None,
            verdict=VersionVerdict.UNCHANGED.value,
            document_id=decision.document_id,
            version_id=decision.version_id,
            content_sha256=content_sha256,
            job_status="SKIPPED",
            version_no=None,
            is_new_version=False,
        )
        # 同一路由两种状态码：已存在的资源不算「创建」，返回 200。
        return JSONResponse(status_code=status.HTTP_200_OK, content=body.model_dump(mode="json"))

    # ── 登记文档与版本：走知识模块的 service（不在 A 的目录，无法并入下面的事务）──
    if decision.document_id is None:
        # 先确认知识库有可写代次与 Embedding 配置：缺配置时在登记任何东西之前就报错，
        # 而不是留下一个永远停在「排队中」、却没有任何任务会去处理的版本。
        await container.ensure_default_generation(ctx, kb_id)
        doc = await container.documents.create_document(
            ctx, kb_id=kb_id, title=filename, source_type="upload"
        )
        document_id = doc.document_id
        existing_versions: list = []
    else:
        document_id = decision.document_id
        # 版本号由知识模块在事务内分配（先锁文档行），并发上传不会重号。
        existing_versions = await container.documents.list_versions(ctx, document_id)

    # 若之前同哈希版本登记过但未发布生效，直接复用该版本恢复入库，避免卡死。
    reused = next((v for v in existing_versions if v.content_sha256 == content_sha256), None)
    is_new_version = False
    if reused is not None:
        version = reused
        if version.status == VersionStatus.READY.value:
            # 内容命中了历史已入库版本（例如用户重传旧文件想「回滚」）：不生成新版本、
            # 不重新排队，也不切生效指针——否则前端会提示「新版本已受理」却永远不生效。
            active = next((item for item in existing_versions if item.is_active), None)
            note = f"内容与历史版本 v{version.version_no} 一致，未重新入库。"
            if active is not None:
                note += f"当前生效的是 v{active.version_no}，上传旧文件不会切换生效版本。"
            body = UploadAcceptedResponse(
                job_id=None,
                verdict=VersionVerdict.UNCHANGED.value,
                document_id=document_id,
                version_id=version.version_id,
                content_sha256=content_sha256,
                job_status="SKIPPED",
                version_no=version.version_no,
                is_new_version=False,
                note=note,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK, content=body.model_dump(mode="json")
            )
        await container.ensure_default_generation(ctx, kb_id)
        # 这个版本已经有任务在排队或执行：返回原任务，不重复排队——
        # 否则同一版本会被并行入库两遍，版本状态也会被翻回「排队中」。
        open_job = await _open_job(container, ctx, version.version_id)
        if open_job is not None:
            body = UploadAcceptedResponse(
                job_id=open_job.job_id,
                verdict=decision.verdict.value,
                document_id=document_id,
                version_id=version.version_id,
                content_sha256=content_sha256,
                job_status="QUEUED",
                version_no=version.version_no,
                is_new_version=False,
                note="该版本正在入库，已返回原有任务。",
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK, content=body.model_dump(mode="json")
            )
        # 之前失败或中断的版本：状态排回队列，等 Worker 重新领取。
        async with container.session_factory() as db:
            await container.version_status.mark_queued(
                ctx,
                VersionRef(
                    workspace_id=ctx.workspace_id,
                    kb_id=kb_id,
                    document_id=document_id,
                    version_id=version.version_id,
                ),
                db,
            )
            await db.commit()
    else:
        await container.ensure_default_generation(ctx, kb_id)
        version = await container.documents.register_version(
            ctx,
            document_id=document_id,
            content_sha256=content_sha256,
            status=VersionStatus.QUEUED,
        )
        is_new_version = True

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

    # 投递：队列模式由 INGEST_QUEUE 显式决定（celery 交给后台 Worker，inline 在本进程内跑完）。
    # 投递失败不能让任务假装「已排队」：置 FAILED 后把可重试的 503 抛给调用方。
    try:
        await resolve_queue(container).enqueue(payload)
    except DomainError as exc:
        await _mark_job_failed(container, ctx, payload, exc.message)
        raise

    return UploadAcceptedResponse(
        job_id=job_id,
        verdict=decision.verdict.value,
        document_id=document_id,
        version_id=version.version_id,
        content_sha256=content_sha256,
        job_status="QUEUED",
        version_no=version.version_no,
        is_new_version=is_new_version,
    )


def _require_job_visible(ctx: AuthContext, snapshot: object) -> None:
    """任务必须存在，且（对普通用户而言）是自己发起的；否则一律 404。"""
    from pyknora.modules.ingestion.jobs import JobSnapshot

    assert isinstance(snapshot, JobSnapshot | type(None))
    if snapshot is None:
        raise not_found("任务不存在。")
    if not ctx.is_admin and snapshot.actor_id != ctx.actor_id:
        raise not_found("任务不存在。")


@router.get("/ingestion-jobs/{job_id}", response_model=JobStatusView)
async def get_ingestion_job(
    job_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> JobStatusView:
    """查询入库任务状态与当前阶段；普通用户只能看到自己发起的任务。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        snapshot = await load_job(db, job_id=job_id, workspace_id=ctx.workspace_id)
    _require_job_visible(ctx, snapshot)
    # 必须先查库才知道 kb_id，因此鉴权放在查询之后；跨租户在上一步已查不到。
    if snapshot.kb_id is not None:
        await authz.require_kbs(ctx, [snapshot.kb_id], GrantLevel.READ)
    return snapshot.view


@router.post(
    "/ingestion-jobs/{job_id}/retry",
    response_model=JobStatusView,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_csrf)],
)
async def retry_ingestion_job(
    job_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> JobStatusView:
    """手动重试一个已失败的任务：重新排队并投递；不是失败终态则 409。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        snapshot = await load_job(db, job_id=job_id, workspace_id=ctx.workspace_id)
    _require_job_visible(ctx, snapshot)
    if snapshot.kb_id is not None:
        await authz.require_kbs(ctx, [snapshot.kb_id], GrantLevel.READ)

    payload = await container.job_maintenance.retry(job_id=job_id, workspace_id=ctx.workspace_id)
    try:
        await resolve_queue(container).enqueue(payload)
    except DomainError as exc:
        # 已重新排队却投递失败：回写失败，不让任务与版本停在 QUEUED。
        await _mark_job_failed(container, ctx, payload, exc.message)
        raise
    async with container.session_factory() as db:
        return (await load_job(db, job_id=job_id, workspace_id=ctx.workspace_id)).view
