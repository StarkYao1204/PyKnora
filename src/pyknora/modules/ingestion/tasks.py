"""入库 Worker 任务编排：领取事务 → 事务外慢活 → 提交事务 → 失败事务。

边界：
- 本模块只做**编排**，不实现任务表、不发队列、不连数据库。任务状态推进与事务边界
  通过本地 Protocol 注入（``JobControl`` / ``UnitOfWork``），实现由装配层 / Worker 提供。
- 不改 ``contracts/`` 的跨模块类型；编排所需的端口在本文件内声明。

事务（为什么不是「一个任务一个事务」）：
1. **领取事务**：任务置 RUNNING、登记尝试、版本置 PARSING，立刻提交——处理中状态对外可见，
   前端轮询才能看到「运行中」和当前阶段。
2. **慢活在事务之外**：读原件、解析（含识别降级）、切片、嵌入。调用外部模型时不占数据库连接，
   也不持任务行锁；每个阶段用短事务上报，同时刷新心跳。
3. **提交事务**：失效门禁 → 写切片正文与索引 → 发布（带版本序号保护）→ 任务 SUCCEEDED。
   任一步失败整体回滚，不留半成品索引。
4. **失败事务**：尝试置 FAILED；瞬时错误把任务排回队列（尝试号 +1、退避后再投），
   否则任务与版本都置 FAILED。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from pyknora.contracts.enums import IngestStage, JobStatus, JobType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import Chunker, ChunkPolicy, DocumentParser
from pyknora.contracts.knowledge import (
    AttemptRef,
    JobPayloadV1,
    PublishPort,
    VersionJudgePort,
    VersionRef,
    VersionStatusPort,
)
from pyknora.contracts.models import ModelProviderPort
from pyknora.contracts.retrieval import IndexCleanupPort, IndexWritePort
from pyknora.shared.heartbeat import HEARTBEAT_INTERVAL_SECONDS, run_with_heartbeat

from .chunk_store import ChunkStore
from .chunking import chunk_policy_for
from .cleanup import CLEANUP_BATCH_SIZE, CleanupStore
from .failures import TIMEOUT, classify_failure
from .service import Tokenizer, build_entries

logger = logging.getLogger(__name__)

# ── 本地编排端口（不放 contracts，避免改共享文件）──────────────────────────


class UnitOfWork(Protocol):
    """向处理器提供短事务：每次 ``transaction()`` 结束即提交，异常即回滚。"""

    def transaction(self) -> AbstractAsyncContextManager[Any]: ...


class JobControl(Protocol):
    """任务状态与阶段的写入口；实现方负责条件更新，防过期任务覆盖新尝试。"""

    def claim(self, payload: JobPayloadV1, tx: object) -> Awaitable[AttemptRef | None]:
        """条件更新领取任务；工作区/库/文档/尝试号任一失效返回 None（不执行）。"""
        ...

    def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> Awaitable[None]:
        """上报当前阶段进度，同时刷新任务心跳。"""
        ...

    def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> Awaitable[None]:
        """终结本次尝试；本尝试已不是当前尝试时抛错，让提交事务整体回滚。"""
        ...

    def fail(
        self,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        *,
        error_class: str,
        reason: str,
        retryable: bool,
        retry_delay_s: int,
        max_auto_retries: int,
        tx: object,
    ) -> Awaitable[str]:
        """登记失败。返回 FAIL_RETRY（已排回队列）/ FAIL_TERMINAL（判失败）/ FAIL_STALE（本尝试已过期，未改动）。"""
        ...


class GenerationResolver(Protocol):
    """取当前生效索引代次；归 C 的 GenerationPort，A 不自己造代次。"""

    def active_generation(self, payload: JobPayloadV1, tx: object) -> Awaitable[uuid.UUID]: ...


class SourceBytes(Protocol):
    """取原始文件字节；实现方按 payload 的目标版本读取。"""

    def fetch(self, payload: JobPayloadV1, tx: object) -> Awaitable[bytes]: ...


# JobControl.fail 的结论。
FAIL_RETRY = "retry"
FAIL_TERMINAL = "terminal"
FAIL_STALE = "stale"

# 退避重试的起始等待（秒），每次翻倍。
RETRY_BASE_DELAY_SECONDS = 30
RETRY_MAX_DELAY_SECONDS = 600

# 协程被取消（软超时、进程级中断）时登记的失败原因。
INTERRUPTED_REASON = "任务执行被中断（超时或进程取消），未完成"


def retry_delay_for(attempt_no: int, base: int = RETRY_BASE_DELAY_SECONDS) -> int:
    """第 1 次失败等 30 秒，第 2 次 60 秒，以此类推，上限 600 秒。"""
    return min(base * 2 ** max(attempt_no - 1, 0), RETRY_MAX_DELAY_SECONDS)


def _join_notes(notes: list[str]) -> str | None:
    """解析提示合并成一句话；没有提示时为空，任务详情照旧不带说明。"""
    return "；".join(note for note in notes if note) or None


async def _record_interruption(
    uow: UnitOfWork,
    deps: TaskDeps,
    payload: JobPayloadV1,
    attempt: AttemptRef,
    ref: VersionRef | None,
) -> None:
    """协程被取消后，把任务（以及入库任务的版本）登记为超时失败。

    尽力而为：登记本身失败只记日志，取消照常向上传播，任务由巡检按卡死收尾。
    """
    try:
        async with uow.transaction() as tx:
            verdict = await deps.job_control.fail(
                payload,
                attempt,
                error_class=TIMEOUT,
                reason=INTERRUPTED_REASON,
                retryable=False,
                retry_delay_s=0,
                max_auto_retries=0,
                tx=tx,
            )
            if verdict == FAIL_TERMINAL and ref is not None:
                await deps.version_status.mark_failed(deps.ctx, ref, tx)
    except Exception:  # noqa: BLE001 - 中断后的收尾不能再抛出新的异常盖住取消
        logger.exception("任务被中断后登记超时失败未成功：job_id=%s", payload.job_id)


# ── 编排结果与依赖 ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class TaskOutcome:
    """一次尝试的结论，供 Worker / 测试断言，不写库。"""

    status: JobStatus
    written: int = 0
    reason: str | None = None
    stages: tuple[IngestStage, ...] = ()
    error_class: str | None = None
    # True 表示失败事务已把任务排回队列；调用方应携带 next_payload 重新投递。
    retry_scheduled: bool = False
    next_payload: JobPayloadV1 | None = None
    # 重新投递前应等待的秒数。
    countdown: int = 0


@dataclass(frozen=True)
class TaskDeps:
    """全部依赖由装配层注入；单元测试用 Fake 替换，不起数据库。"""

    ctx: AuthContext
    parser: DocumentParser
    chunker: Chunker
    policy: ChunkPolicy
    model_provider: ModelProviderPort
    index_writer: IndexWritePort
    job_control: JobControl
    generation_resolver: GenerationResolver
    source_bytes: SourceBytes
    tokenize: Tokenizer
    version_status: VersionStatusPort
    # 自动重试预算：连续失败最多自动重排几次（不含首次执行）。
    auto_retry_budget: int = 2
    # 退避重试的起始等待（秒），每次翻倍；由配置注入，测试可调小。
    retry_base_delay: int = RETRY_BASE_DELAY_SECONDS
    # 慢阶段（整篇嵌入）期间回写心跳的间隔（秒）；巡检的卡死阈值远大于它。
    heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS
    # 版本判定仍留位不调用（JobPayloadV1 缺 document_name/content_sha256）。
    version_judge: VersionJudgePort | None = None
    # 发布已接通：注入 PublishPort 后，在索引写入成功、同一事务内切换生效版本。
    publisher: PublishPort | None = None
    # 切片正文存储：注入后 Worker 会在提交事务里把正文落 document_chunks。
    chunk_store: ChunkStore | None = None
    # 删除清理（D7）：分批删本模块的切片 / 原件，并通过端口删检索模块的索引条目。
    cleanup_store: CleanupStore | None = None
    index_cleanup: IndexCleanupPort | None = None


# ── 主流程 ──────────────────────────────────────────────────────────────


def version_ref_of(payload: JobPayloadV1) -> VersionRef:
    """payload 的四个归属字段构造 VersionRef；INGEST_FILE 的 validator 已保证非空。"""
    return VersionRef(
        workspace_id=payload.workspace_id,
        kb_id=payload.kb_id,
        document_id=payload.document_id,
        version_id=payload.version_id,
    )


async def run_ingest_file(payload: JobPayloadV1, deps: TaskDeps, uow: UnitOfWork) -> TaskOutcome:
    """执行一个 INGEST_FILE 任务尝试，返回状态结论；异常不外抛，统一转成 FAILED。

    状态机：QUEUED → RUNNING → SUCCEEDED / FAILED；领取失败 → CANCELLED（不发布）。
    阶段：FETCH → PARSE → CHUNK → EMBED → INDEX → PUBLISH → DONE。
    """
    if payload.job_type is not JobType.INGEST_FILE:
        return TaskOutcome(
            status=JobStatus.CANCELLED,
            reason=f"不是 INGEST_FILE 任务：{payload.job_type.value}",
        )
    ref = version_ref_of(payload)

    # 事务①：领取即提交。领取失败 = 工作区/库/文档/尝试号失效：终止且不发布（失效门禁）。
    async with uow.transaction() as tx:
        attempt = await deps.job_control.claim(payload, tx)
        if attempt is not None:
            await deps.version_status.mark_parsing(deps.ctx, ref, tx)
    if attempt is None:
        return TaskOutcome(status=JobStatus.CANCELLED, reason="任务尝试已失效，拒绝执行与发布")

    seen: list[IngestStage] = []

    async def report(stage: IngestStage, tx: object | None = None) -> None:
        """上报阶段；没给事务就自己开一个短事务（顺便刷新心跳）。"""
        seen.append(stage)
        if tx is not None:
            await deps.job_control.stage(attempt, stage, tx)
            return
        async with uow.transaction() as own:
            await deps.job_control.stage(attempt, stage, own)

    try:
        async with uow.transaction() as tx:
            await report(IngestStage.FETCH, tx)
            raw = await deps.source_bytes.fetch(payload, tx)

        # 慢活：全部在事务之外。识别降级在解析器内部逐页上报 OCR / VISION 阶段。
        await report(IngestStage.PARSE)
        parsed = await deps.parser.parse(deps.ctx, raw, SourceType.FILE, report=report)
        await report(IngestStage.CHUNK)
        # PDF/DOCX 抽出的文本没有 # 标题，SECTION 策略会静默退化为按行切；
        # 先按正文结构校正策略，让行为可预期。
        policy = chunk_policy_for(parsed, deps.policy)
        chunks = await deps.chunker.chunk(deps.ctx, parsed, policy)
        await report(IngestStage.EMBED)
        # 先取当前可写代次：切片 ID 与索引条目都按代次隔离，重建不会覆盖旧正文。
        async with uow.transaction() as tx:
            generation_id = await deps.generation_resolver.active_generation(payload, tx)

        async def heartbeat() -> None:
            # 整篇嵌入可能连续几分钟不出进度：定时回写心跳，巡检才不会把慢任务当成卡死。
            async with uow.transaction() as own:
                await deps.job_control.stage(attempt, IngestStage.EMBED, own)

        entries = await run_with_heartbeat(
            lambda: build_entries(
                deps.ctx,
                ref,
                chunks,
                deps.model_provider,
                deps.tokenize,
                generation_id=generation_id,
            ),
            heartbeat,
            interval_seconds=deps.heartbeat_interval_seconds,
        )

        # 事务②：正文、索引、发布、终结同进同退。先写后发：索引写成功才切生效版本；
        # 切换失败由本事务回滚连带索引一起撤销。
        async with uow.transaction() as tx:
            await report(IngestStage.INDEX, tx)
            written = await deps.index_writer.upsert_pending(attempt, generation_id, entries, tx)
            if deps.chunk_store is not None:
                # 正文与索引共用本事务：不会出现「引用能查到正文、检索却搜不到」的半成品。
                await deps.chunk_store.save(tx, ref, chunks, parsed, generation_id)
            await report(IngestStage.PUBLISH, tx)
            if deps.publisher is not None:
                await deps.publisher.activate_version(deps.ctx, ref, tx)
            await report(IngestStage.DONE, tx)
            # 解析提示（例如被跳过的页）随成功一起落库，由任务详情带给用户。
            await deps.job_control.finish(
                attempt, JobStatus.SUCCEEDED, _join_notes(parsed.notes), tx
            )
        return TaskOutcome(status=JobStatus.SUCCEEDED, written=written, stages=tuple(seen))
    except asyncio.CancelledError:
        # 协程被取消（软超时、进程级中断）：``except Exception`` 接不住它。先尽量把任务与版本
        # 收敛为超时失败再原样抛出，否则任务会一直停在 RUNNING，直到被巡检当作卡死重排。
        await _record_interruption(uow, deps, payload, attempt, ref)
        raise
    except Exception as exc:  # noqa: BLE001 - 任务边界：任何失败都收敛为 FAILED + 可读原因
        kind = classify_failure(exc)
        reason = f"{type(exc).__name__}: {exc}"
        # 事务③：提交事务已回滚；这里另起事务登记失败，否则「任务失败」这个事实会一起消失。
        async with uow.transaction() as tx:
            verdict = await deps.job_control.fail(
                payload,
                attempt,
                error_class=kind.error_class,
                reason=reason,
                retryable=kind.transient,
                retry_delay_s=retry_delay_for(attempt.attempt_no, deps.retry_base_delay),
                max_auto_retries=deps.auto_retry_budget,
                tx=tx,
            )
            if verdict == FAIL_RETRY:
                await deps.version_status.mark_queued(deps.ctx, ref, tx)
            elif verdict == FAIL_TERMINAL:
                await deps.version_status.mark_failed(deps.ctx, ref, tx)
        retry_scheduled = verdict == FAIL_RETRY
        return TaskOutcome(
            status=JobStatus.FAILED,
            reason=reason,
            stages=tuple(seen),
            error_class=kind.error_class,
            retry_scheduled=retry_scheduled,
            next_payload=(
                payload.model_copy(update={"expected_attempt_no": attempt.attempt_no + 1})
                if retry_scheduled
                else None
            ),
            countdown=retry_delay_for(attempt.attempt_no, deps.retry_base_delay)
            if retry_scheduled
            else 0,
        )


# ── 删除清理（D7）────────────────────────────────────────────────────────


async def run_cleanup_document(
    payload: JobPayloadV1, deps: TaskDeps, uow: UnitOfWork
) -> TaskOutcome:
    """删除文档后的清理：索引条目 → 切片正文 → 原件，分批回收。"""
    if payload.job_type is not JobType.CLEANUP_DOCUMENT:
        return TaskOutcome(
            status=JobStatus.CANCELLED,
            reason=f"不是 CLEANUP_DOCUMENT 任务：{payload.job_type.value}",
        )
    return await _run_cleanup(payload, deps, uow)


async def run_cleanup_kb(payload: JobPayloadV1, deps: TaskDeps, uow: UnitOfWork) -> TaskOutcome:
    """删除知识库后的清理：回收该库全部索引条目、切片正文与原件。"""
    if payload.job_type is not JobType.CLEANUP_KB:
        return TaskOutcome(
            status=JobStatus.CANCELLED,
            reason=f"不是 CLEANUP_KB 任务：{payload.job_type.value}",
        )
    return await _run_cleanup(payload, deps, uow)


async def _run_cleanup(payload: JobPayloadV1, deps: TaskDeps, uow: UnitOfWork) -> TaskOutcome:
    """执行一次清理尝试。

    领取走专用分支（不校验文档仍存活，因为此时目标已软删）。三种存储按
    「索引 → 切片 → 原件」顺序各自分批删到零；每批一个短事务并刷心跳。
    删除语句自带「目标已软删」守卫，重复执行安全。
    """
    store = deps.cleanup_store
    index = deps.index_cleanup
    if store is None or index is None:
        raise RuntimeError("清理任务缺少依赖：cleanup_store / index_cleanup 未注入")

    async with uow.transaction() as tx:
        attempt = await deps.job_control.claim(payload, tx)
    if attempt is None:
        return TaskOutcome(status=JobStatus.CANCELLED, reason="清理任务尝试已失效，跳过")

    scope = {
        "workspace_id": payload.workspace_id,
        "kb_id": payload.kb_id,
        "document_id": payload.document_id,
    }
    removed = 0

    async def delete_index(tx: object) -> int:
        return await index.delete_scope(**scope, limit=CLEANUP_BATCH_SIZE, tx=tx)

    async def delete_chunks(tx: object) -> int:
        return await store.delete_chunks(tx, **scope, limit=CLEANUP_BATCH_SIZE)

    async def delete_blobs(tx: object) -> int:
        return await store.delete_blobs(tx, **scope, limit=CLEANUP_BATCH_SIZE)

    try:
        for delete_batch in (delete_index, delete_chunks, delete_blobs):
            while True:
                async with uow.transaction() as tx:
                    count = await delete_batch(tx)
                    await deps.job_control.stage(attempt, IngestStage.CLEANUP, tx)
                removed += count
                if count < CLEANUP_BATCH_SIZE:
                    break
        async with uow.transaction() as tx:
            await deps.job_control.finish(attempt, JobStatus.SUCCEEDED, None, tx)
        return TaskOutcome(
            status=JobStatus.SUCCEEDED, written=removed, stages=(IngestStage.CLEANUP,)
        )
    except asyncio.CancelledError:
        await _record_interruption(uow, deps, payload, attempt, None)
        raise
    except Exception as exc:  # noqa: BLE001 - 任务边界：任何失败都收敛为失败 / 重试
        kind = classify_failure(exc)
        reason = f"{type(exc).__name__}: {exc}"
        delay = retry_delay_for(attempt.attempt_no, deps.retry_base_delay)
        async with uow.transaction() as tx:
            verdict = await deps.job_control.fail(
                payload,
                attempt,
                error_class=kind.error_class,
                reason=reason,
                retryable=kind.transient,
                retry_delay_s=delay,
                max_auto_retries=deps.auto_retry_budget,
                tx=tx,
            )
        retry_scheduled = verdict == FAIL_RETRY
        return TaskOutcome(
            status=JobStatus.FAILED,
            reason=reason,
            error_class=kind.error_class,
            retry_scheduled=retry_scheduled,
            next_payload=(
                payload.model_copy(update={"expected_attempt_no": attempt.attempt_no + 1})
                if retry_scheduled
                else None
            ),
            countdown=delay if retry_scheduled else 0,
        )


def make_attempt(payload: JobPayloadV1) -> AttemptRef:
    """从载荷构造 AttemptRef；attempt_id 按 (job_id, attempt_no) 稳定推导，重试幂等。"""
    attempt_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"pyknora/attempt/{payload.job_id}/{payload.expected_attempt_no}"
    )
    return AttemptRef(
        workspace_id=payload.workspace_id,
        job_id=payload.job_id,
        attempt_id=attempt_id,
        attempt_no=payload.expected_attempt_no,
        target_id=payload.target_id,
    )


# Worker 入口自动发现用：模块级导出本模块可注册的任务。
TASK_HANDLERS: dict[str, Callable[[JobPayloadV1, TaskDeps, UnitOfWork], Awaitable[TaskOutcome]]] = {
    JobType.INGEST_FILE.value: run_ingest_file,
    JobType.CLEANUP_DOCUMENT.value: run_cleanup_document,
    JobType.CLEANUP_KB.value: run_cleanup_kb,
}
