"""Worker 任务编排单测：领取/失效门禁/状态机/阶段上报/发布，全部 Fake，不起数据库。"""

from dataclasses import replace
from uuid import uuid4

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import ActorType, IngestStage, JobStatus, JobType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1
from pyknora.contracts.models import EmbeddingBatch
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.parsing import TextParser
from pyknora.modules.ingestion.tasks import TaskDeps, make_attempt, run_ingest_file
from pyknora.worker.app import collect_handlers

RAW = "第一章 报销范围\n住宿费上限 500 元\n餐补每日 100 元\n".encode()


class StubEmbeddingProvider:
    """按 embed_texts 契约返回确定性向量。"""

    def __init__(self) -> None:
        self.config_id = uuid4()

    async def embed_texts(self, ctx, texts, migration_plan=None):
        return EmbeddingBatch(
            model_config_id=self.config_id,
            dimension=3,
            vectors=[[0.1, 0.2, 0.3] for _ in texts],
        )


class FakeJobControl:
    """记录领取/阶段/终结；claim=None 模拟失效门禁。"""

    def __init__(self, *, claimable: bool = True) -> None:
        self.claimable = claimable
        self.stages: list[IngestStage] = []
        self.finished: list[tuple[JobStatus, str | None]] = []

    async def claim(self, payload, tx):
        return make_attempt(payload) if self.claimable else None

    async def stage(self, attempt, stage, tx):
        self.stages.append(stage)

    async def finish(self, attempt, status, reason, tx):
        self.finished.append((status, reason))


class FixedGeneration:
    def __init__(self) -> None:
        self.generation_id = uuid4()

    async def active_generation(self, payload, tx):
        return self.generation_id


class FixedBytes:
    def __init__(self, raw: bytes = RAW, *, fail: bool = False) -> None:
        self.raw = raw
        self.fail = fail

    async def fetch(self, payload, tx):
        if self.fail:
            raise OSError("读取原文失败")
        return self.raw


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
    payload: JobPayloadV1, *, claimable: bool = True, fetch_fail: bool = False
) -> tuple[TaskDeps, FakeJobControl, FakeIndexWritePort]:
    control = FakeJobControl(claimable=claimable)
    writer = FakeIndexWritePort()
    writer.set_valid_attempt(make_attempt(payload))
    deps = TaskDeps(
        ctx=_ctx(),
        parser=TextParser(),
        chunker=TextChunker(),
        policy=ChunkPolicy(chunk_size=2, chunk_overlap=0, strategy="LINES"),
        model_provider=StubEmbeddingProvider(),
        index_writer=writer,
        job_control=control,
        generation_resolver=FixedGeneration(),
        source_bytes=FixedBytes(fail=fetch_fail),
        tokenize=lambda text: [text],
    )
    return deps, control, writer


async def test_valid_attempt_runs_full_pipeline():
    payload = _payload()
    deps, control, writer = _deps(payload)

    outcome = await run_ingest_file(payload, deps, object())

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written > 0
    assert outcome.stages == (
        IngestStage.FETCH,
        IngestStage.PARSE,
        IngestStage.CHUNK,
        IngestStage.EMBED,
        IngestStage.INDEX,
        IngestStage.PUBLISH,
        IngestStage.DONE,
    )
    assert control.finished == [(JobStatus.SUCCEEDED, None)]
    assert len(writer.store.list_entries(workspace_id=payload.workspace_id)) == outcome.written


async def test_stale_attempt_is_cancelled_without_publish():
    """领取失败（工作区/库/文档/尝试号失效）→ CANCELLED，不写索引、不发布。"""
    payload = _payload()
    deps, control, writer = _deps(payload, claimable=False)

    outcome = await run_ingest_file(payload, deps, object())

    assert outcome.status is JobStatus.CANCELLED
    assert "失效" in (outcome.reason or "")
    assert outcome.stages == ()
    assert control.finished == []  # 没领取就不该终结任何尝试
    assert writer.store.list_entries(workspace_id=payload.workspace_id) == []


async def test_failure_marks_failed_with_readable_reason_and_no_partial_index():
    payload = _payload()
    deps, control, writer = _deps(payload, fetch_fail=True)

    outcome = await run_ingest_file(payload, deps, object())

    assert outcome.status is JobStatus.FAILED
    assert "OSError" in (outcome.reason or "") and "读取原文失败" in (outcome.reason or "")
    assert control.finished and control.finished[0][0] is JobStatus.FAILED
    assert list(writer.store.list_entries()) == []


async def test_wrong_job_type_is_cancelled():
    """非 INGEST_FILE 不应被这个处理器执行。"""
    payload = _payload().model_copy(update={"job_type": JobType.CLEANUP_KB})
    deps, control, _ = _deps(payload)

    outcome = await run_ingest_file(payload, deps, object())

    assert outcome.status is JobStatus.CANCELLED
    assert control.finished == []


def test_make_attempt_is_stable():
    payload = _payload()
    assert make_attempt(payload) == make_attempt(payload)
    assert isinstance(make_attempt(payload), AttemptRef)
    assert make_attempt(payload).attempt_no == payload.expected_attempt_no


def test_worker_autodiscovers_ingest_task():
    handlers = collect_handlers()
    assert JobType.INGEST_FILE.value in handlers
    assert callable(handlers[JobType.INGEST_FILE.value])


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
    deps, control, writer = _deps(payload)
    deps = replace(deps, publisher=publisher)

    outcome = await run_ingest_file(payload, deps, object())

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
    deps, control, _ = _deps(payload)
    deps = replace(deps, publisher=FailingPublisher())

    outcome = await run_ingest_file(payload, deps, object())

    assert outcome.status is JobStatus.FAILED
    assert "发布失败" in (outcome.reason or "")
    assert control.finished[0][0] is JobStatus.FAILED
