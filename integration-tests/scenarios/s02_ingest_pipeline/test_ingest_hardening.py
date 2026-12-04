"""真实 PG 入库加固集成测试（默认跳过，需显式开启）。

准备与运行：
    docker compose -f docker/docker-compose.test.yml up -d
    DATABASE_URL=<测试库> uv run alembic upgrade head
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=<测试库> \
        uv run pytest integration-tests/scenarios/s02_ingest_pipeline/test_ingest_hardening.py -v

验证两段短事务、失败分类与重试、过期尝试门禁、发布保护、巡检、手动重试与切片正文接线，
全部走真实的 PostgresJobControl / PostgresPublisher / JobMaintenance，只有模型调用用替身。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from dataclasses import dataclass
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from pyknora.app.container import build_container
from pyknora.contracts.enums import ActorType, GenerationStatus, JobStatus, JobType
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import JobPayloadV1, SourceRef
from pyknora.modules.identity.tenancy.models import Workspace
from pyknora.modules.ingestion.failures import PERMANENT, STUCK, TRANSIENT
from pyknora.modules.ingestion.jobs import load_job
from pyknora.modules.ingestion.maintenance import JobMaintenance
from pyknora.modules.ingestion.models import IngestJob, SourceBlob
from pyknora.modules.ingestion.parsing import FileParser, ParseError
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase, Source
from pyknora.modules.models.config.models import ModelConfig
from pyknora.modules.models.providers.embeddings import EmbeddingProvider
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.shared.security.envelope import derive_master_key, encrypt_secret

pytestmark = pytest.mark.skipif(
    os.environ.get("PYKNORA_PG_INTEGRATION") != "1",
    reason="需要真实 PG 与已执行的 alembic upgrade head",
)

DATABASE_URL = os.environ.get(
    "PYKNORA_TEST_DATABASE_URL",
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test",
)
MASTER_KEY_RAW = "integration-test-master-key"
MASTER_KEY = derive_master_key(MASTER_KEY_RAW)
RAW_V1 = (
    "# 差旅报销办法\n"
    "第一条 住宿费按城市分级，上限 500 元每晚，须提供发票。\n"
    "第二条 餐补按日计算，每日 100 元，需附行程单与审批记录。\n"
    "第三条 市内交通凭票据实报销，不得重复申领或跨月合并。\n"
    "第四条 超标部分自行承担，特殊情形须事前审批并留档。\n"
).encode()
RAW_V2 = RAW_V1.replace("500 元".encode(), "650 元".encode()).replace(
    "100 元".encode(), "120 元".encode()
)


@dataclass(frozen=True)
class Env:
    container: object
    payload: JobPayloadV1
    ids: dict[str, uuid.UUID]

    @property
    def maintenance(self) -> JobMaintenance:
        return self.container.job_maintenance


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _payload(
    ids: dict[str, uuid.UUID], version_id: uuid.UUID, *, attempt_no: int = 1
) -> JobPayloadV1:
    return JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id=ids["ws"],
        job_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        actor_type=ActorType.SERVICE,
        expected_attempt_no=attempt_no,
        target_id=version_id,
        kb_id=ids["kb"],
        document_id=ids["doc"],
        version_id=version_id,
    )


def _job_row(payload: JobPayloadV1) -> IngestJob:
    return IngestJob(
        job_id=payload.job_id,
        workspace_id=payload.workspace_id,
        kb_id=payload.kb_id,
        job_type=JobType.INGEST_FILE.value,
        status=JobStatus.QUEUED.value,
        expected_attempt_no=payload.expected_attempt_no,
        idempotency_key=f"{payload.job_id}:{payload.expected_attempt_no}",
        payload=payload.model_dump(mode="json"),
        target_id=payload.target_id,
    )


@pytest.fixture
async def env():
    ids = {key: uuid.uuid4() for key in ("ws", "kb", "doc", "v1", "config", "generation")}
    payload = _payload(ids, ids["v1"])
    settings = Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        master_key=MASTER_KEY_RAW,
        ingest_queue="inline",
    )
    container = build_container(settings)
    async with session_scope(container.session_factory) as session:
        session.add_all(
            [
                Workspace(workspace_id=ids["ws"], name=f"it-{ids['ws']}"),
                ModelConfig(
                    model_config_id=ids["config"],
                    workspace_id=ids["ws"],
                    model_type="EMBEDDING",
                    config_version=1,
                    provider="mock",
                    endpoint="in-memory://mock",
                    model_name="mock-embed",
                    api_key_ciphertext=encrypt_secret("fake-api-key", MASTER_KEY, 1),
                    api_key_masked="****",
                    key_version=1,
                    timeout_ms=1000,
                    status="ACTIVE",
                    probe_result={"embedding_dimension": 8},
                ),
                KnowledgeBase(kb_id=ids["kb"], workspace_id=ids["ws"], name="差旅制度"),
                Document(
                    document_id=ids["doc"],
                    kb_id=ids["kb"],
                    workspace_id=ids["ws"],
                    title="差旅报销办法",
                    source_type="FILE",
                    # S3 起文档归属上传者：引用读取按归属二次鉴权，夹具与真实流水线保持一致。
                    owner_user_id=payload.actor_id,
                    active_version_id=None,
                ),
                DocumentVersion(
                    version_id=ids["v1"],
                    document_id=ids["doc"],
                    version_no=1,
                    content_sha256=_digest(RAW_V1),
                    status="QUEUED",
                ),
                Source(
                    source_id=uuid.uuid4(),
                    workspace_id=ids["ws"],
                    kb_id=ids["kb"],
                    document_id=ids["doc"],
                    version_id=ids["v1"],
                    source_type="FILE",
                    locator={"kind": "TEXT_LINES"},
                    imported_by=payload.actor_id,
                    content_sha256=_digest(RAW_V1),
                ),
                SourceBlob(
                    version_id=ids["v1"],
                    workspace_id=ids["ws"],
                    kb_id=ids["kb"],
                    document_id=ids["doc"],
                    content=RAW_V1,
                    content_sha256=_digest(RAW_V1),
                ),
                IndexGeneration(
                    id=ids["generation"],
                    workspace_id=ids["ws"],
                    kb_id=ids["kb"],
                    config_fingerprint={"embedding_config_id": str(ids["config"])},
                    fingerprint_sha256="0" * 64,
                    status=GenerationStatus.ACTIVE,
                ),
                _job_row(payload),
            ]
        )
    yield Env(container=container, payload=payload, ids=ids)
    scope = {"ws": str(ids["ws"]), "kb": str(ids["kb"]), "doc": str(ids["doc"])}
    async with session_scope(container.session_factory) as session:
        conn = await session.connection()
        for stmt in (
            "DELETE FROM search_entries WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM document_chunks WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM job_attempts WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM ingest_jobs WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM source_blobs WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM sources WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM document_versions WHERE document_id = CAST(:doc AS uuid)",
            "DELETE FROM documents WHERE document_id = CAST(:doc AS uuid)",
            "DELETE FROM knowledge_bases WHERE kb_id = CAST(:kb AS uuid)",
            "DELETE FROM model_configs WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM index_generations WHERE workspace_id = CAST(:ws AS uuid)",
            "DELETE FROM workspaces WHERE workspace_id = CAST(:ws AS uuid)",
        ):
            await conn.execute(text(stmt), scope)
    await container.engine.dispose()


async def _scalar(env: Env, sql: str, **params: object) -> object:
    async with env.container.session_factory() as db:
        conn = await db.connection()
        return (await conn.execute(text(sql), params)).scalar_one()


async def _execute(env: Env, sql: str, **params: object) -> None:
    async with env.container.session_factory() as db:
        conn = await db.connection()
        await conn.execute(text(sql), params)
        await db.commit()


async def _view(env: Env, payload: JobPayloadV1):
    async with env.container.session_factory() as db:
        snapshot = await load_job(db, job_id=payload.job_id, workspace_id=payload.workspace_id)
    assert snapshot is not None
    return snapshot.view


async def _wait_for_stage(env: Env, payload: JobPayloadV1, stage: str) -> object:
    """轮询到任务进入某个阶段为止（上限 10 秒）；期间只允许处于排队或运行中。"""
    for _ in range(200):
        view = await _view(env, payload)
        if view.stage is not None and view.stage.value == stage:
            return view
        assert view.status in {JobStatus.QUEUED, JobStatus.RUNNING}, view
        await asyncio.sleep(0.05)
    raise AssertionError(f"任务没有在 10 秒内进入阶段 {stage}")


async def _version_status(env: Env) -> str:
    return await _scalar(
        env,
        "SELECT status FROM document_versions WHERE version_id = CAST(:v AS uuid)",
        v=str(env.ids["v1"]),
    )


def _gate_embedding(monkeypatch) -> asyncio.Event:
    """把嵌入调用挡在闸门前：模拟慢活，用来观察处理中的状态。"""
    gate = asyncio.Event()
    original = EmbeddingProvider.embed_texts

    async def blocked(self, ctx, texts, migration_plan=None):
        await gate.wait()
        return await original(self, ctx, texts, migration_plan)

    monkeypatch.setattr(EmbeddingProvider, "embed_texts", blocked)
    return gate


def _fail_embedding(monkeypatch, *, times: int) -> None:
    """让前 ``times`` 次嵌入调用连接超时，之后恢复正常。"""
    original = EmbeddingProvider.embed_texts
    left = {"count": times}

    async def flaky(self, ctx, texts, migration_plan=None):
        if left["count"] > 0:
            left["count"] -= 1
            raise httpx.ConnectTimeout("模型网关连接超时")
        return await original(self, ctx, texts, migration_plan)

    monkeypatch.setattr(EmbeddingProvider, "embed_texts", flaky)


# ── 处理中状态可见 ────────────────────────────────────────────────────────


async def test_stages_are_visible_while_processing(env: Env, monkeypatch):
    """领取即提交：处理期间轮询能看到 RUNNING、当前阶段与版本的 PARSING。"""
    gate = _gate_embedding(monkeypatch)
    task = asyncio.create_task(env.container.ingestion.run(env.payload))
    try:
        view = await _wait_for_stage(env, env.payload, "EMBED")
        assert view.status is JobStatus.RUNNING
        assert view.stage is not None and view.stage.value == "EMBED"
        assert await _version_status(env) == "PARSING"
    finally:
        gate.set()
    outcome = await task

    assert outcome.status is JobStatus.SUCCEEDED
    final = await _view(env, env.payload)
    assert final.status is JobStatus.SUCCEEDED
    # 终态不报「当前阶段」。
    assert final.stage is None
    assert await _version_status(env) == "READY"


async def test_excerpt_returns_chunk_text_and_locator(env: Env):
    """切片正文接线后，引用取回的是切片正文与定位，不再是整篇文档。"""
    outcome = await env.container.ingestion.run(env.payload)
    assert outcome.status is JobStatus.SUCCEEDED

    chunk_id = await _scalar(
        env,
        "SELECT chunk_id FROM document_chunks WHERE version_id = CAST(:v AS uuid) "
        "ORDER BY chunk_no LIMIT 1",
        v=str(env.ids["v1"]),
    )
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.SERVICE,
        # 用上传者本人做上下文：普通用户只能读取归属自己的文档（S3 归属过滤）。
        actor_id=env.payload.actor_id,
        workspace_id=env.ids["ws"],
    )
    excerpt = await env.container.content_reader.get_excerpt(
        ctx,
        SourceRef(
            workspace_id=env.ids["ws"],
            kb_id=env.ids["kb"],
            document_id=env.ids["doc"],
            version_id=env.ids["v1"],
            chunk_id=chunk_id,
        ),
    )
    whole = RAW_V1.decode()
    assert excerpt.text in whole
    assert len(excerpt.text) < len(whole)
    assert excerpt.locator.kind == "TEXT_LINES"
    assert excerpt.locator.line_start is not None


# ── 失败分类与重试 ────────────────────────────────────────────────────────


async def test_transient_failure_is_rescheduled_then_succeeds(env: Env, monkeypatch):
    """模型网关超时：任务排回队列（尝试号 +1、退避 30 秒），重跑后成功。"""
    _fail_embedding(monkeypatch, times=1)

    first = await env.container.ingestion.run(env.payload)

    assert first.status is JobStatus.FAILED
    assert first.error_class == TRANSIENT
    assert first.retry_scheduled is True
    assert first.next_payload is not None
    assert first.next_payload.expected_attempt_no == 2
    assert first.countdown == 30
    view = await _view(env, env.payload)
    assert view.status is JobStatus.QUEUED
    assert view.will_retry is True
    assert view.stage is None
    assert view.error_class == TRANSIENT
    assert "超时" in (view.failure_reason or "")
    assert view.next_retry_at is not None
    assert await _version_status(env) == "QUEUED"
    assert (
        await _scalar(
            env,
            "SELECT auto_retries FROM ingest_jobs WHERE job_id = CAST(:j AS uuid)",
            j=str(env.payload.job_id),
        )
        == 1
    )
    assert (
        await _scalar(
            env,
            "SELECT error_class FROM job_attempts WHERE job_id = CAST(:j AS uuid) "
            "AND attempt_no = 1",
            j=str(env.payload.job_id),
        )
        == TRANSIENT
    )

    second = await env.container.ingestion.run(first.next_payload)

    assert second.status is JobStatus.SUCCEEDED
    assert (await _view(env, env.payload)).status is JobStatus.SUCCEEDED
    assert await _version_status(env) == "READY"
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM job_attempts WHERE job_id = CAST(:j AS uuid) "
            "AND status = 'SUCCEEDED'",
            j=str(env.payload.job_id),
        )
        == 1
    )


async def test_transient_failure_exhausts_budget_then_fails(env: Env, monkeypatch):
    """一直超时：首次 + 2 次自动重试后判失败，版本也判失败。"""
    _fail_embedding(monkeypatch, times=99)
    payload = env.payload
    outcomes = []
    for _ in range(3):
        outcome = await env.container.ingestion.run(payload)
        outcomes.append(outcome)
        if outcome.next_payload is not None:
            payload = outcome.next_payload

    assert [outcome.retry_scheduled for outcome in outcomes] == [True, True, False]
    assert payload.expected_attempt_no == 3
    view = await _view(env, env.payload)
    assert view.status is JobStatus.FAILED
    assert view.will_retry is False
    assert view.error_class == TRANSIENT
    assert await _version_status(env) == "FAILED"
    assert (
        await _scalar(
            env,
            "SELECT auto_retries FROM ingest_jobs WHERE job_id = CAST(:j AS uuid)",
            j=str(env.payload.job_id),
        )
        == 2
    )


async def test_permanent_failure_is_terminal(env: Env, monkeypatch):
    """解析失败是确定性的：不重试，任务与版本都判失败，不留索引。"""

    async def broken(self, ctx, raw, source_type, *, report=None):
        raise ParseError("解析失败：文件损坏")

    monkeypatch.setattr(FileParser, "parse", broken)

    outcome = await env.container.ingestion.run(env.payload)

    assert outcome.status is JobStatus.FAILED
    assert outcome.error_class == PERMANENT
    assert outcome.retry_scheduled is False
    view = await _view(env, env.payload)
    assert view.status is JobStatus.FAILED
    assert view.error_class == PERMANENT
    assert "文件损坏" in (view.failure_reason or "")
    assert await _version_status(env) == "FAILED"
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM ingest_jobs WHERE job_id = CAST(:j AS uuid) "
            "AND finished_at IS NOT NULL",
            j=str(env.payload.job_id),
        )
        == 1
    )


async def test_manual_retry_requeues_failed_job(env: Env, monkeypatch):
    """手动重试：失败任务重新排队并拿到全新的重试预算；非失败终态不能重试。"""
    # 前 3 次调用（首次 + 两次自动重试）超时；手动重试后的第 4 次调用恢复正常。
    _fail_embedding(monkeypatch, times=3)
    payload = env.payload
    for _ in range(3):
        outcome = await env.container.ingestion.run(payload)
        payload = outcome.next_payload or payload
    assert (await _view(env, env.payload)).status is JobStatus.FAILED

    with pytest.raises(DomainError) as exc_info:
        await env.maintenance.retry(job_id=uuid.uuid4(), workspace_id=env.ids["ws"])
    assert exc_info.value.status == 404

    next_payload = await env.maintenance.retry(
        job_id=env.payload.job_id, workspace_id=env.ids["ws"]
    )

    assert next_payload.expected_attempt_no == 4
    view = await _view(env, env.payload)
    assert view.status is JobStatus.QUEUED
    assert view.will_retry is False
    assert await _version_status(env) == "QUEUED"
    assert (
        await _scalar(
            env,
            "SELECT auto_retries FROM ingest_jobs WHERE job_id = CAST(:j AS uuid)",
            j=str(env.payload.job_id),
        )
        == 0
    )
    # 已排队的任务不能再次「重试」。
    with pytest.raises(DomainError) as conflict:
        await env.maintenance.retry(job_id=env.payload.job_id, workspace_id=env.ids["ws"])
    assert conflict.value.status == 409

    # 第 4 次调用恢复正常：手动重试后的那次执行成功，版本就绪。
    final = await env.container.ingestion.run(next_payload)
    assert final.status is JobStatus.SUCCEEDED
    assert await _version_status(env) == "READY"


# ── 过期尝试与发布保护 ────────────────────────────────────────────────────


async def test_stale_attempt_cannot_publish_after_reschedule(env: Env, monkeypatch):
    """被巡检重排的旧尝试晚到：提交事务里的门禁拒绝它，索引不重复、状态不被改写。"""
    gate = _gate_embedding(monkeypatch)
    stale_task = asyncio.create_task(env.container.ingestion.run(env.payload))
    try:
        await _wait_for_stage(env, env.payload, "EMBED")
        swept = await env.maintenance.sweep_stuck(stuck_after=timedelta(0), max_auto_retries=2)
    finally:
        gate.set()
    mine = [item for item in swept.requeued if item.job_id == env.payload.job_id]
    assert len(mine) == 1
    fresh_payload = mine[0]
    assert fresh_payload.expected_attempt_no == 2

    fresh = await env.container.ingestion.run(fresh_payload)
    stale = await stale_task

    assert fresh.status is JobStatus.SUCCEEDED
    assert stale.status is JobStatus.FAILED
    assert stale.retry_scheduled is False
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM search_entries WHERE version_id = CAST(:v AS uuid)",
            v=str(env.ids["v1"]),
        )
        == fresh.written
    )
    view = await _view(env, env.payload)
    assert view.status is JobStatus.SUCCEEDED
    assert view.attempt_no == 2
    assert await _version_status(env) == "READY"


async def test_older_version_finishing_late_does_not_override_newer(env: Env):
    """同一文档的新版本先生效后，晚完成的旧版本只置就绪、不切生效指针。"""
    v2 = uuid.uuid4()
    payload_v2 = _payload(env.ids, v2)
    async with env.container.session_factory() as db:
        db.add_all(
            [
                DocumentVersion(
                    version_id=v2,
                    document_id=env.ids["doc"],
                    version_no=2,
                    content_sha256=_digest(RAW_V2),
                    status="QUEUED",
                ),
                SourceBlob(
                    version_id=v2,
                    workspace_id=env.ids["ws"],
                    kb_id=env.ids["kb"],
                    document_id=env.ids["doc"],
                    content=RAW_V2,
                    content_sha256=_digest(RAW_V2),
                ),
                _job_row(payload_v2),
            ]
        )
        await db.commit()

    newer = await env.container.ingestion.run(payload_v2)
    older = await env.container.ingestion.run(env.payload)

    assert newer.status is JobStatus.SUCCEEDED
    assert older.status is JobStatus.SUCCEEDED
    assert (
        await _scalar(
            env,
            "SELECT active_version_id FROM documents WHERE document_id = CAST(:d AS uuid)",
            d=str(env.ids["doc"]),
        )
        == v2
    )
    assert await _version_status(env) == "READY"


# ── 巡检 ──────────────────────────────────────────────────────────────────


async def test_sweep_requeues_stuck_lost_and_respects_retry_wait(env: Env, monkeypatch):
    gate = _gate_embedding(monkeypatch)
    task = asyncio.create_task(env.container.ingestion.run(env.payload))
    try:
        await _wait_for_stage(env, env.payload, "EMBED")
        # 运行中但没有心跳 → 尝试判 STUCK，并带着新的尝试号重排。
        swept = await env.maintenance.sweep_stuck(stuck_after=timedelta(0), max_auto_retries=2)
    finally:
        gate.set()
    await task
    mine = [item for item in swept.requeued if item.job_id == env.payload.job_id]
    assert len(mine) == 1 and env.payload.job_id not in swept.failed
    assert mine[0].expected_attempt_no == 2
    assert (
        await _scalar(
            env,
            "SELECT error_class FROM job_attempts WHERE job_id = CAST(:j AS uuid) "
            "AND attempt_no = 1",
            j=str(env.payload.job_id),
        )
        == STUCK
    )
    assert await _version_status(env) == "QUEUED"

    # 排队中却没人领（丢消息）且已经过了重试等待时间 → 原样补投，尝试号不变。
    await _execute(
        env,
        "UPDATE ingest_jobs SET updated_at = now() - interval '1 hour' WHERE job_id = CAST(:j AS uuid)",
        j=str(env.payload.job_id),
    )
    lost = await env.maintenance.sweep_stuck(stuck_after=timedelta(0), max_auto_retries=2)
    assert [
        item.expected_attempt_no for item in lost.requeued if item.job_id == env.payload.job_id
    ] == [2]

    # 还在等退避的重试不算丢消息。
    await _execute(
        env,
        "UPDATE ingest_jobs SET next_retry_at = now() + interval '1 hour', "
        "updated_at = now() - interval '1 hour' WHERE job_id = CAST(:j AS uuid)",
        j=str(env.payload.job_id),
    )
    waiting = await env.maintenance.sweep_stuck(stuck_after=timedelta(0), max_auto_retries=2)
    assert env.payload.job_id not in {item.job_id for item in waiting.requeued}


async def test_sweep_fails_running_job_when_budget_is_exhausted(env: Env, monkeypatch):
    """运行中卡死且自动重试预算已用完 → 任务与版本一起判失败。"""
    await _execute(
        env,
        "UPDATE ingest_jobs SET auto_retries = 2 WHERE job_id = CAST(:j AS uuid)",
        j=str(env.payload.job_id),
    )
    gate = _gate_embedding(monkeypatch)
    task = asyncio.create_task(env.container.ingestion.run(env.payload))
    try:
        await _wait_for_stage(env, env.payload, "EMBED")
        swept = await env.maintenance.sweep_stuck(stuck_after=timedelta(0), max_auto_retries=2)
    finally:
        gate.set()
    await task

    assert env.payload.job_id not in {item.job_id for item in swept.requeued}
    assert env.payload.job_id in swept.failed
    view = await _view(env, env.payload)
    assert view.status is JobStatus.FAILED
    assert view.error_class == STUCK
    assert await _version_status(env) == "FAILED"


async def test_stuck_job_without_heartbeat_is_not_swept_before_timeout(env: Env):
    """刚排队、还没到巡检阈值的任务不会被重复补投。"""
    untouched = await env.maintenance.sweep_stuck(
        stuck_after=timedelta(hours=1), max_auto_retries=2
    )
    assert env.payload.job_id not in {item.job_id for item in untouched.requeued}
