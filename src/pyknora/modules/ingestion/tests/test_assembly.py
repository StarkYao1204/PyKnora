"""装配入口端到端单测：自动发现 → 装配 → 跑完整条链，全部 Fake，不起库不接队列。"""

from uuid import uuid4

from pyknora.contracts.enums import ActorType, IngestStage, JobStatus, JobType
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.modules.ingestion.assembly import DEV_DIMENSION, build_ingest_deps
from pyknora.modules.ingestion.tasks import make_attempt, run_ingest_file
from pyknora.worker.app import collect_handlers

RAW = (
    "# 差旅报销办法\n"
    "第一条 住宿费按城市分级，上限 500 元每晚，须提供发票。\n"
    "第二条 餐补按日计算，每日 100 元，需附行程单与审批记录。\n"
    "第三条 市内交通凭票据实报销，不得重复申领或跨月合并。\n"
    "第四条 超标部分自行承担，特殊情形须事前审批并留档。\n"
).encode()
# chunk_size / chunk_overlap 的单位是「行」不是字符（见 chunking.py），取 2/1 保证多片。
POLICY = ChunkPolicy(chunk_size=2, chunk_overlap=1, strategy="LINES")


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


async def test_assembly_runs_full_pipeline_via_discovered_handler():
    """装配能被 Worker 自动发现驱动，一路跑到索引写入，且条目来自 devtools 的 Fake。"""
    assert collect_handlers()[JobType.INGEST_FILE.value] is run_ingest_file
    payload = _payload()
    assembly = build_ingest_deps(payload, RAW, policy=POLICY)

    outcome = await assembly.run(payload)

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written > 1  # 小 chunk_size 保证切出多片，不是单片糊过去
    assert outcome.stages == (
        IngestStage.FETCH,
        IngestStage.PARSE,
        IngestStage.CHUNK,
        IngestStage.EMBED,
        IngestStage.INDEX,
        IngestStage.PUBLISH,
        IngestStage.DONE,
    )
    entries = assembly.index_writer.query_entries(workspace_id=payload.workspace_id)
    assert len(entries) == outcome.written
    assert all(e.embedding_config_id == assembly.model_config_id for e in entries)
    assert all(e.dimension == DEV_DIMENSION and len(e.embedding) == DEV_DIMENSION for e in entries)
    assert all(e.keyword_tokens for e in entries)
    assert assembly.job_control.finished == [(JobStatus.SUCCEEDED, None)]


async def test_repeat_run_is_idempotent():
    """同一任务条投两次，稳定 chunk_id + UPSERT 让索引条目不增长。"""
    payload = _payload()
    assembly = build_ingest_deps(payload, RAW, policy=POLICY)

    first = await assembly.run(payload)
    second = await assembly.run(payload)

    assert first.status is second.status is JobStatus.SUCCEEDED
    assert first.written == second.written
    assert len(assembly.index_writer.query_entries()) == first.written


async def test_invalidated_attempt_writes_nothing():
    """尝试失效时索引端口拒绝写入，任务收敛为 FAILED 且不留半成品。"""
    payload = _payload()
    assembly = build_ingest_deps(payload, RAW, policy=POLICY)
    assembly.index_writer.invalidate_attempt(make_attempt(payload))

    outcome = await assembly.run(payload)

    assert outcome.status is JobStatus.FAILED
    # DomainError 的 str(exc) 只带消息不带错误码，按消息断言。
    assert "Ingestion attempt is stale" in (outcome.reason or "")
    assert assembly.index_writer.query_entries() == []


async def test_injected_tokenizer_is_used():
    """分词可注入：证明生产能换成检索侧同一套，而不用改流水线代码。"""
    payload = _payload()
    assembly = build_ingest_deps(payload, RAW, policy=POLICY, tokenize=lambda text: ["OVERRIDE"])

    outcome = await assembly.run(payload)

    assert outcome.status is JobStatus.SUCCEEDED
    assert all(e.keyword_tokens == ["OVERRIDE"] for e in assembly.index_writer.query_entries())


async def test_injected_index_writer_is_used():
    """索引端口可注入：装配不覆盖外部对象，也不改动它的门禁状态。"""
    payload = _payload()
    writer = FakeIndexWritePort()
    writer.set_valid_attempt(make_attempt(payload))
    assembly = build_ingest_deps(payload, RAW, policy=POLICY, index_writer=writer)

    outcome = await assembly.run(payload)

    assert assembly.index_writer is writer
    assert outcome.status is JobStatus.SUCCEEDED
    assert len(writer.query_entries()) == outcome.written


async def test_unclaimable_attempt_is_cancelled_without_writes():
    """领取失败即失效门禁：CANCELLED，且一步都不执行。"""
    payload = _payload()
    assembly = build_ingest_deps(payload, RAW, policy=POLICY, claimable=False)

    outcome = await assembly.run(payload)

    assert outcome.status is JobStatus.CANCELLED
    assert outcome.stages == ()
    assert assembly.job_control.finished == []
    assert assembly.index_writer.query_entries() == []
