"""Worker 任务编排单测：三段事务的顺序、阶段上报、失败分类与重试、发布保护，全部 Fake。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import ActorType, IngestStage, JobStatus, JobType
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1
from pyknora.contracts.models import EmbeddingBatch
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.modules.ingestion.assembly import MemoryUnitOfWork, RecordingVersionStatus
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.failures import PERMANENT, TIMEOUT, TRANSIENT
from pyknora.modules.ingestion.parsing import ParseError, TextParser
from pyknora.modules.ingestion.tasks import (
    FAIL_RETRY,
    FAIL_STALE,
    FAIL_TERMINAL,
    TaskDeps,
    make_attempt,
    retry_delay_for,
    run_ingest_file,
)
from pyknora.worker.app import collect_handlers

RAW = "第一章 报销范围\n住宿费上限 500 元\n餐补每日 100 元\n".encode()
FULL_STAGES = (
    IngestStage.FETCH,
    IngestStage.PARSE,
    IngestStage.CHUNK,
    IngestStage.EMBED,
    IngestStage.INDEX,
    IngestStage.PUBLISH,
    IngestStage.DONE,
)


class StubEmbeddingProvider:
    """按 embed_texts 契约返回确定性向量；``fail_with`` 模拟模型网关故障。"""

    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.config_id = uuid4()
        self.fail_with = fail_with

    async def embed_texts(self, ctx, texts, migration_plan=None):
        if self.fail_with is not None:
            raise self.fail_with
        return EmbeddingBatch(
            model_config_id=self.config_id,
            dimension=3,
            vectors=[[0.1, 0.2, 0.3] for _ in texts],
        )


class StaleAttemptError(RuntimeError):
    """本次尝试已不是任务的当前尝试。"""


class FakeJobControl:
    """记录领取/阶段/终结/失败；``claimable=False`` 模拟失效门禁。"""

    def __init__(
        self,
        *,
        claimable: bool = True,
        verdict: str | None = None,
        stale_at_finish: bool = False,
    ) -> None:
        self.claimable = claimable
        self.verdict = verdict
        self.stale_at_finish = stale_at_finish
        self.stages: list[IngestStage] = []
        self.finished: list[tuple[JobStatus, str | None]] = []
        self.failures: list[dict] = []

    async def claim(self, payload, tx):
        return make_attempt(payload) if self.claimable else None

    async def stage(self, attempt, stage, tx):
        self.stages.append(stage)

    async def finish(self, attempt, status, reason, tx):
        if self.stale_at_finish:
            raise StaleAttemptError("尝试已不是当前尝试")
        self.finished.append((status, reason))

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
        self.failures.append(
            {
                "error_class": error_class,
                "reason": reason,
                "retryable": retryable,
                "delay": retry_delay_s,
                "budget": max_auto_retries,
            }
        )
        self.finished.append((JobStatus.FAILED, reason))
        return self.verdict or (FAIL_RETRY if retryable else FAIL_TERMINAL)


class FixedGeneration:
    def __init__(self) -> None:
        self.generation_id = uuid4()

    async def active_generation(self, payload, tx):
        return self.generation_id


class FailingParser:
    async def parse(self, ctx, raw, source_type, *, report=None):
        raise ParseError("解析失败：文件不是合法 UTF-8 编码")


class FixedBytes:
    def __init__(self, raw: bytes = RAW, *, fail: bool = False) -> None:
        self.raw = raw
        self.fail = fail

    async def fetch(self, payload, tx):
        if self.fail:
            raise OSError("读取原文失败")
        return self.raw


class RecordingChunkStore:
    """记录保存调用，验证它与索引写入同在提交事务里。"""

    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def save(self, tx, ref, chunks, parsed, generation_id=None):
        self.log.append("chunks")


def _payload() -> JobPayloadV1:
    return JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id=uuid4(),
        job_id=uuid4(),
        request_id=uuid4(),
        actor_id=uuid4(),
        actor_type=ActorType.SERVICE,
        expected_attempt_no=1,
        target_id=uuid4(),
        kb_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
    )


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid4(),
        actor_type=ActorType.SERVICE,
        actor_id=uuid4(),
        workspace_id=uuid4(),
    )


def _deps(
    payload: JobPayloadV1,
    *,
    claimable: bool = True,
    fetch_fail: bool = False,
    control: FakeJobControl | None = None,
    model_provider=None,
    parser=None,
    extra: dict | None = None,
) -> tuple[TaskDeps, FakeJobControl, FakeIndexWritePort, RecordingVersionStatus]:
    control = control or FakeJobControl(claimable=claimable)
    writer = FakeIndexWritePort()
    writer.set_valid_attempt(make_attempt(payload))
    deps = TaskDeps(
        ctx=_ctx(),
        parser=parser or TextParser(),
        chunker=TextChunker(),
        policy=ChunkPolicy(chunk_size=2, chunk_overlap=0, strategy="LINES"),
        model_provider=model_provider or StubEmbeddingProvider(),
        index_writer=writer,
        job_control=control,
        generation_resolver=FixedGeneration(),
        source_bytes=FixedBytes(fail=fetch_fail),
        tokenize=lambda text: [text],
        version_status=RecordingVersionStatus(),
    )
    if extra:
        deps = replace(deps, **extra)
    return deps, control, writer, deps.version_status


# ── 成功路径 ──────────────────────────────────────────────────────────────


async def test_valid_attempt_runs_full_pipeline_in_segmented_transactions():
    payload = _payload()
    deps, control, writer, status = _deps(payload)
    uow = MemoryUnitOfWork()

    outcome = await run_ingest_file(payload, deps, uow)

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written > 0
    assert outcome.stages == FULL_STAGES
    assert control.finished == [(JobStatus.SUCCEEDED, None)]
    assert len(writer.store.list_entries(workspace_id=payload.workspace_id)) == outcome.written
    # 版本状态：领取时置解析中，发布时置就绪（由 publisher 负责）。
    assert [name for name, _ in status.calls] == ["parsing"]
    # 领取事务 1 + 读原件 1 + 三个事务外阶段各 1 + 取代次 1 + 提交事务 1。
    assert uow.transactions == 7


async def test_stale_attempt_is_cancelled_without_publish():
    """领取失败（工作区/库/文档/尝试号失效）→ CANCELLED，不写索引、不发布、不动版本状态。"""
    payload = _payload()
    deps, control, writer, status = _deps(payload, claimable=False)

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.CANCELLED
    assert "失效" in (outcome.reason or "")
    assert outcome.stages == ()
    assert control.finished == []  # 没领取就不该终结任何尝试
    assert writer.store.list_entries(workspace_id=payload.workspace_id) == []
    assert status.calls == []


async def test_chunk_store_is_written_inside_commit_transaction():
    """切片正文与索引写入同在提交事务：记录顺序是先索引、后正文、再发布。"""
    payload = _payload()
    log: list[str] = []

    class LoggingWriter(FakeIndexWritePort):
        async def upsert_pending(self, attempt, generation_id, entries, tx, migration_plan=None):
            log.append("index")
            return await super().upsert_pending(attempt, generation_id, entries, tx, migration_plan)

    class LoggingPublisher:
        async def activate_version(self, ctx, ref, tx):
            log.append("publish")
            return Ack()

    writer = LoggingWriter()
    writer.set_valid_attempt(make_attempt(payload))
    deps, control, _, _ = _deps(
        payload,
        control=FakeJobControl(),
        extra={"chunk_store": RecordingChunkStore(log), "publisher": LoggingPublisher()},
    )
    deps = replace(deps, index_writer=writer)

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.SUCCEEDED
    assert log == ["index", "chunks", "publish"]


# ── 失败路径 ──────────────────────────────────────────────────────────────


async def test_transient_failure_schedules_retry_with_next_attempt():
    """模型网关超时：任务排回队列，携带尝试号 +1 的新载荷，退避 30 秒；版本回到排队。"""
    payload = _payload()
    deps, control, writer, status = _deps(
        payload, model_provider=StubEmbeddingProvider(fail_with=httpx.ConnectTimeout("连接超时"))
    )

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert outcome.error_class == TRANSIENT
    assert outcome.retry_scheduled is True
    assert outcome.next_payload is not None
    assert outcome.next_payload.expected_attempt_no == 2
    assert outcome.countdown == 30
    assert control.failures[0]["error_class"] == TRANSIENT
    assert control.failures[0]["retryable"] is True
    assert [name for name, _ in status.calls] == ["parsing", "queued"]
    assert writer.store.list_entries() == []


async def test_permanent_failure_is_terminal():
    """解析失败是确定性的：不重试，任务与版本都判失败。"""
    payload = _payload()
    deps, control, writer, status = _deps(payload, parser=FailingParser())

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert outcome.error_class == PERMANENT
    assert outcome.retry_scheduled is False
    assert outcome.next_payload is None
    assert "UTF-8" in (outcome.reason or "")
    assert control.failures[0]["retryable"] is False
    assert [name for name, _ in status.calls] == ["parsing", "failed"]
    assert list(writer.store.list_entries()) == []


async def test_stale_attempt_leaves_job_and_version_untouched():
    """提交事务里发现本尝试已过期：失败登记改动 0 行，版本状态不被碰。"""
    payload = _payload()
    control = FakeJobControl(verdict=FAIL_STALE, stale_at_finish=True)
    deps, _, writer, status = _deps(payload, control=control)

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert outcome.retry_scheduled is False
    assert "StaleAttemptError" in (outcome.reason or "")
    assert [name for name, _ in status.calls] == ["parsing"]


async def test_retry_budget_is_passed_from_deps():
    payload = _payload()
    deps, control, _, _ = _deps(payload, model_provider=StubEmbeddingProvider(fail_with=OSError()))
    deps = replace(deps, auto_retry_budget=5)

    await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert control.failures[0]["budget"] == 5


async def test_wrong_job_type_is_cancelled():
    """非 INGEST_FILE 不应被这个处理器执行。"""
    payload = _payload().model_copy(update={"job_type": JobType.CLEANUP_KB})
    deps, control, _, _ = _deps(payload)

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.CANCELLED
    assert control.finished == []


def test_make_attempt_is_stable():
    payload = _payload()
    assert make_attempt(payload) == make_attempt(payload)
    assert isinstance(make_attempt(payload), AttemptRef)
    assert make_attempt(payload).attempt_no == payload.expected_attempt_no


def test_retry_delay_backs_off_and_is_capped():
    assert [retry_delay_for(number) for number in (1, 2, 3, 4)] == [30, 60, 120, 240]
    assert retry_delay_for(20) == 600


def test_worker_autodiscovers_ingest_task():
    handlers = collect_handlers()
    assert JobType.INGEST_FILE.value in handlers
    assert callable(handlers[JobType.INGEST_FILE.value])


# ── 发布 ──────────────────────────────────────────────────────────────────


class RecordingPublisher:
    """记录发布调用；验证它排在 INDEX 之后、DONE 之前。"""

    def __init__(self) -> None:
        self.refs: list[object] = []

    async def activate_version(self, ctx, ref, tx):
        self.refs.append(ref)
        return Ack()


class FailingPublisher:
    async def activate_version(self, ctx, ref, tx):
        raise RuntimeError("发布失败")


async def test_publisher_is_called_after_index():
    payload = _payload()
    publisher = RecordingPublisher()
    deps, control, writer, _ = _deps(payload)
    deps = replace(deps, publisher=publisher)

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.SUCCEEDED
    assert IngestStage.PUBLISH in outcome.stages
    assert outcome.stages.index(IngestStage.PUBLISH) < outcome.stages.index(IngestStage.DONE)
    assert len(publisher.refs) == 1
    assert publisher.refs[0].version_id == payload.version_id
    assert len(writer.store.list_entries()) == outcome.written
    assert control.finished == [(JobStatus.SUCCEEDED, None)]


async def test_publish_failure_marks_failed():
    """发布失败收敛成 FAILED；真实事务下索引会随之回滚（Fake 无事务，此处只验状态）。"""
    payload = _payload()
    deps, control, _, _ = _deps(payload)
    deps = replace(deps, publisher=FailingPublisher())

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert "发布失败" in (outcome.reason or "")
    assert control.finished[0][0] is JobStatus.FAILED


@pytest.mark.parametrize(
    "verdict, expected_status, version_calls",
    [(FAIL_RETRY, True, ["parsing", "queued"]), (FAIL_TERMINAL, False, ["parsing", "failed"])],
)
async def test_failure_verdict_drives_version_status(verdict, expected_status, version_calls):
    """任务表给出的结论决定版本状态：排回队列 → QUEUED；判失败 → FAILED。"""
    payload = _payload()
    control = FakeJobControl(verdict=verdict)
    deps, _, _, status = _deps(
        payload,
        control=control,
        model_provider=StubEmbeddingProvider(fail_with=httpx.ReadTimeout("慢")),
    )

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.retry_scheduled is expected_status
    assert [name for name, _ in status.calls] == version_calls


# ── 修复回归 ──────────────────────────────────────────────────────────────


async def test_transient_upstream_error_reschedules_instead_of_failing():
    """Embedding 上游限流（retryable 的 DomainError）：任务排回队列重试，而不是直接判失败。"""
    payload = _payload()
    limited = DomainError(
        "UPSTREAM_UNAVAILABLE", "Embedding 服务暂时不可用（HTTP 429）", retryable=True
    )
    deps, control, writer, status = _deps(
        payload, model_provider=StubEmbeddingProvider(fail_with=limited)
    )

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.FAILED
    assert outcome.error_class == TRANSIENT
    assert outcome.retry_scheduled is True and outcome.countdown > 0
    assert outcome.next_payload is not None
    assert outcome.next_payload.expected_attempt_no == 2
    assert writer.store.list_entries(workspace_id=payload.workspace_id) == []
    # 等待重试：版本回到排队中，而不是标成失败。
    assert ("queued", payload.version_id) in status.calls
    assert ("failed", payload.version_id) not in status.calls


async def test_cancelled_attempt_is_recorded_as_timeout():
    """协程在嵌入阶段被取消：先把任务与版本登记为超时失败，再把取消原样抛出。

    ``except Exception`` 接不住 CancelledError；不登记的话任务会一直停在 RUNNING，
    直到被巡检当作卡死重排。
    """

    class CancellingProvider:
        async def embed_texts(self, ctx, texts, migration_plan=None):
            raise asyncio.CancelledError()

    payload = _payload()
    deps, control, writer, status = _deps(payload, model_provider=CancellingProvider())

    with pytest.raises(asyncio.CancelledError):
        await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert control.finished == [(JobStatus.FAILED, "任务执行被中断（超时或进程取消），未完成")]
    assert control.failures[-1]["error_class"] == TIMEOUT
    assert ("failed", payload.version_id) in status.calls
    assert writer.store.list_entries(workspace_id=payload.workspace_id) == []


class NotedParser(TextParser):
    """解析结果带提示（例如 PDF 有若干页没有可提取的文字）。"""

    NOTE = "PDF 共 3 页，第 2 页没有可提取的文字，已跳过。"

    async def parse(self, ctx, raw, source_type, *, report=None):
        parsed = await super().parse(ctx, raw, source_type, report=report)
        return parsed.model_copy(update={"notes": [self.NOTE]})


async def test_parse_notes_are_reported_with_success():
    """解析提示随成功一起交给任务详情，而不是只在日志里留一行。"""
    payload = _payload()
    deps, control, writer, status = _deps(payload, parser=NotedParser())

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.SUCCEEDED
    assert control.finished == [(JobStatus.SUCCEEDED, NotedParser.NOTE)]


async def test_long_embedding_keeps_the_job_alive_with_heartbeats():
    """整篇嵌入期间定时回写心跳：巡检据此区分「慢」与「卡死」。"""

    class SlowProvider:
        def __init__(self) -> None:
            self.config_id = uuid4()

        async def embed_texts(self, ctx, texts, migration_plan=None):
            await asyncio.sleep(0.12)
            return EmbeddingBatch(
                model_config_id=self.config_id,
                dimension=3,
                vectors=[[0.1, 0.2, 0.3] for _ in texts],
            )

    payload = _payload()
    deps, control, writer, status = _deps(
        payload, model_provider=SlowProvider(), extra={"heartbeat_interval_seconds": 0.02}
    )

    outcome = await run_ingest_file(payload, deps, MemoryUnitOfWork())

    assert outcome.status is JobStatus.SUCCEEDED
    # 阶段上报一次 + 等待期间多次心跳；没有心跳时就只有 1 次。
    assert control.stages.count(IngestStage.EMBED) >= 3
