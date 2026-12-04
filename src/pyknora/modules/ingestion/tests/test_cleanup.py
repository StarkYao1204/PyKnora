"""删除清理单测：分批顺序、幂等、领取失效、失败重试、调度器登记与投递。"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ActorType, IngestStage, JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import ContentMaintenance, JobPayloadV1
from pyknora.modules.ingestion import models as ingestion_models  # noqa: F401
from pyknora.modules.ingestion.cleanup import CleanupScheduler
from pyknora.modules.ingestion.models import IngestJob
from pyknora.modules.ingestion.tasks import (
    FAIL_RETRY,
    TaskDeps,
    make_attempt,
    run_cleanup_document,
    run_cleanup_kb,
)
from pyknora.shared.db.base import Base


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


def _payload(job_type: JobType = JobType.CLEANUP_DOCUMENT) -> JobPayloadV1:
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4() if job_type is JobType.CLEANUP_DOCUMENT else None
    return JobPayloadV1(
        job_type=job_type,
        workspace_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        expected_attempt_no=1,
        target_id=document_id or kb_id,
        kb_id=kb_id,
        document_id=document_id,
    )


class _UnitOfWork:
    def __init__(self) -> None:
        self.transactions = 0

    def transaction(self):
        self.transactions += 1
        return _Transaction()


class _Transaction:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _JobControl:
    def __init__(self, *, claimable: bool = True, verdict: str | None = None) -> None:
        self.claimable = claimable
        self.verdict = verdict
        self.stages: list[IngestStage] = []
        self.finished: list[JobStatus] = []
        self.failures: list[dict] = []

    async def claim(self, payload, tx):
        return make_attempt(payload) if self.claimable else None

    async def stage(self, attempt, stage, tx):
        self.stages.append(stage)

    async def finish(self, attempt, status, reason, tx):
        self.finished.append(status)

    async def fail(
        self,
        payload,
        attempt,
        *,
        error_class,
        reason,
        retryable,
        retry_delay_s,
        max_auto_retries,
        tx,
    ):
        self.failures.append({"error_class": error_class, "retryable": retryable})
        return self.verdict or (FAIL_RETRY if retryable else "terminal")


class _IndexCleanup:
    def __init__(self, remaining: int, order: list[str]) -> None:
        self.remaining = remaining
        self.order = order

    async def delete_scope(self, *, workspace_id, kb_id, document_id, limit, tx):
        self.order.append("index")
        taken = min(self.remaining, limit)
        self.remaining -= taken
        return taken


class _CleanupStore:
    def __init__(self, *, chunks: int, blobs: int, order: list[str]) -> None:
        self.remaining = {"chunks": chunks, "blobs": blobs}
        self.order = order

    async def delete_chunks(self, tx, *, workspace_id, kb_id, document_id, limit):
        self.order.append("chunks")
        return self._take("chunks", limit)

    async def delete_blobs(self, tx, *, workspace_id, kb_id, document_id, limit):
        self.order.append("blobs")
        return self._take("blobs", limit)

    def _take(self, name: str, limit: int) -> int:
        taken = min(self.remaining[name], limit)
        self.remaining[name] -= taken
        return taken


class _FailingStore(_CleanupStore):
    async def delete_chunks(self, tx, *, workspace_id, kb_id, document_id, limit):
        raise ConnectionError("数据库连接中断")


def _deps(
    *,
    claimable: bool = True,
    verdict: str | None = None,
    chunks: int = 0,
    blobs: int = 0,
    index: int = 0,
    store=None,
) -> tuple[TaskDeps, _JobControl, _CleanupStore, _IndexCleanup]:
    order: list[str] = []
    control = _JobControl(claimable=claimable, verdict=verdict)
    cleanup_store = store or _CleanupStore(chunks=chunks, blobs=blobs, order=order)
    index_cleanup = _IndexCleanup(index, order)
    deps = TaskDeps(
        ctx=_ctx(),
        parser=None,  # 清理不解析：这些字段只为满足依赖形状
        chunker=None,
        policy=None,
        model_provider=None,
        index_writer=None,
        job_control=control,
        generation_resolver=None,
        source_bytes=None,
        tokenize=lambda text: [],
        version_status=None,
        cleanup_store=cleanup_store,
        index_cleanup=index_cleanup,
    )
    return deps, control, cleanup_store, index_cleanup


async def test_cleanup_deletes_index_chunks_blobs_in_batches_until_empty() -> None:
    payload = _payload()
    deps, control, store, index = _deps(chunks=1200, blobs=10, index=3)

    outcome = await run_cleanup_document(payload, deps, _UnitOfWork())

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written == 1213
    # 顺序：索引 → 切片 → 原件；切片 1200 行按 500/500/200 分三批。
    assert store.order == ["index", "chunks", "chunks", "chunks", "blobs"]
    assert control.finished == [JobStatus.SUCCEEDED]
    assert control.stages == [IngestStage.CLEANUP] * 5
    assert index.remaining == 0
    assert store.remaining == {"chunks": 0, "blobs": 0}


async def test_cleanup_on_empty_scope_succeeds_without_deleting_anything() -> None:
    payload = _payload(JobType.CLEANUP_KB)
    deps, control, _, _ = _deps()

    first = await run_cleanup_kb(payload, deps, _UnitOfWork())
    second = await run_cleanup_kb(payload, deps, _UnitOfWork())

    assert first.status is JobStatus.SUCCEEDED
    assert second.status is JobStatus.SUCCEEDED
    assert first.written == second.written == 0
    # 三个存储各探一次 0 行即结束；重复执行同样成功（幂等）。
    assert control.stages == [IngestStage.CLEANUP] * 6


async def test_cleanup_skips_when_attempt_is_no_longer_claimable() -> None:
    payload = _payload()
    deps, control, store, index = _deps(claimable=False, chunks=10, index=10)

    outcome = await run_cleanup_document(payload, deps, _UnitOfWork())

    assert outcome.status is JobStatus.CANCELLED
    assert store.order == [] and index.remaining == 10
    assert control.finished == [] and control.stages == []


async def test_cleanup_transient_failure_is_scheduled_for_retry() -> None:
    payload = _payload()
    order: list[str] = []
    store = _FailingStore(chunks=10, blobs=0, order=order)
    deps, control, _, _ = _deps(store=store)

    outcome = await run_cleanup_document(payload, deps, _UnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert outcome.retry_scheduled is True
    assert outcome.next_payload is not None
    assert outcome.next_payload.expected_attempt_no == 2
    assert control.failures == [{"error_class": "TRANSIENT", "retryable": True}]


async def test_cleanup_handler_rejects_other_job_types() -> None:
    payload = _payload(JobType.CLEANUP_DOCUMENT)
    deps, control, _, _ = _deps(chunks=10)

    outcome = await run_cleanup_kb(payload, deps, _UnitOfWork())

    assert outcome.status is JobStatus.CANCELLED
    assert control.stages == [] and control.finished == []


# ── 调度器：登记任务行 + 提交后投递 ──────────────────────────────────────


class _Queue:
    def __init__(self) -> None:
        self.sent: list[JobPayloadV1] = []

    async def enqueue(self, payload: JobPayloadV1) -> None:
        self.sent.append(payload)


class _FailingQueue:
    async def enqueue(self, payload: JobPayloadV1) -> None:
        raise RuntimeError("broker 不可用")


async def _make_factory() -> tuple:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def test_scheduler_writes_job_row_then_dispatches_after_commit() -> None:
    engine, factory = await _make_factory()
    try:
        queue = _Queue()
        scheduler = CleanupScheduler(factory, queue)
        assert isinstance(scheduler, ContentMaintenance)
        ctx = _ctx()
        kb_id = uuid.uuid4()
        document_id = uuid.uuid4()

        payload = await scheduler.schedule_document_cleanup(ctx, kb_id, document_id)

        async with factory() as db:
            job = await db.get(IngestJob, payload.job_id)
        assert job is not None
        assert job.job_type == JobType.CLEANUP_DOCUMENT.value
        assert job.status == JobStatus.QUEUED.value
        assert job.expected_attempt_no == 1
        assert job.target_id == document_id
        assert job.payload["document_id"] == str(document_id)
        # 登记不投递；投递是提交后的独立一步。
        assert queue.sent == []

        await scheduler.dispatch(payload)
        assert queue.sent == [payload]
    finally:
        await engine.dispose()


async def test_scheduler_dispatch_failure_does_not_raise() -> None:
    engine, factory = await _make_factory()
    try:
        scheduler = CleanupScheduler(factory, _FailingQueue())
        payload = await scheduler.schedule_kb_cleanup(_ctx(), uuid.uuid4())

        # 投递失败只记日志：任务行仍在，巡检会补投。
        await scheduler.dispatch(payload)

        async with factory() as db:
            job = await db.get(IngestJob, payload.job_id)
        assert job is not None and job.status == JobStatus.QUEUED.value
    finally:
        await engine.dispose()
