"""真实 PG 入库链路集成测试（默认跳过，需显式开启）。

准备与运行：
    docker compose -f docker/docker-compose.test.yml up -d
    uv run alembic upgrade head
    PYKNORA_PG_INTEGRATION=1 uv run pytest integration-tests/scenarios/s02_ingest_pipeline -q

验证的不是 Fake：任务领取 → 原文读取 → 解析切片 → 读库模型配置生成向量 →
PostgresIndexWriter 幂等落 search_entries → 切 documents.active_version_id，
以及发布失败时整批回滚、另起事务登记 FAILED。
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text

from pyknora.app.container import build_container
from pyknora.app.ingest_runtime import IngestionRuntime
from pyknora.contracts.enums import ActorType, GenerationStatus, JobStatus, JobType
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.identity.tenancy.models import Workspace
from pyknora.modules.ingestion.models import IngestJob, SourceBlob
from pyknora.modules.ingestion.postgres import PostgresPublisher
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase, Source
from pyknora.modules.models.config.models import ModelConfig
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
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora",
)
MASTER_KEY_RAW = "integration-test-master-key"
MASTER_KEY = derive_master_key(MASTER_KEY_RAW)
RAW = (
    "# 差旅报销办法\n"
    "第一条 住宿费按城市分级，上限 500 元每晚，须提供发票。\n"
    "第二条 餐补按日计算，每日 100 元，需附行程单与审批记录。\n"
    "第三条 市内交通凭票据实报销，不得重复申领或跨月合并。\n"
    "第四条 超标部分自行承担，特殊情形须事前审批并留档。\n"
).encode()


@dataclass(frozen=True)
class Env:
    container: object
    payload: JobPayloadV1
    ids: dict[str, uuid.UUID]


def _seed_objects(ids: dict[str, uuid.UUID], payload: JobPayloadV1) -> list[object]:
    digest = hashlib.sha256(RAW).hexdigest()
    config_id = ids["config"]
    return [
        Workspace(workspace_id=ids["ws"], name=f"it-{ids['ws']}"),
        ModelConfig(
            model_config_id=config_id,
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
            active_version_id=None,
        ),
        DocumentVersion(
            version_id=ids["version"],
            document_id=ids["doc"],
            version_no=1,
            content_sha256=digest,
            status="READY",
        ),
        Source(
            source_id=ids["source"],
            workspace_id=ids["ws"],
            kb_id=ids["kb"],
            document_id=ids["doc"],
            version_id=ids["version"],
            source_type="FILE",
            locator={"kind": "TEXT_LINES"},
            imported_by=payload.actor_id,
            content_sha256=digest,
        ),
        SourceBlob(
            version_id=ids["version"],
            workspace_id=ids["ws"],
            kb_id=ids["kb"],
            document_id=ids["doc"],
            content=RAW,
            content_sha256=digest,
        ),
        IndexGeneration(
            id=ids["generation"],
            workspace_id=ids["ws"],
            kb_id=ids["kb"],
            config_fingerprint={"embedding_config_id": str(config_id)},
            fingerprint_sha256="0" * 64,
            status=GenerationStatus.ACTIVE,
        ),
        IngestJob(
            job_id=payload.job_id,
            workspace_id=ids["ws"],
            kb_id=ids["kb"],
            job_type=JobType.INGEST_FILE.value,
            status=JobStatus.QUEUED.value,
            expected_attempt_no=1,
            idempotency_key=f"{payload.job_id}:1",
            payload=payload.model_dump(mode="json"),
            target_id=payload.target_id,
        ),
    ]


_CLEANUP = [
    "DELETE FROM search_entries WHERE workspace_id = CAST(:ws AS uuid)",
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
]


@pytest.fixture
async def env():
    ids = {
        key: uuid.uuid4()
        for key in ("ws", "kb", "doc", "version", "source", "config", "generation")
    }
    payload = JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id=ids["ws"],
        job_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        actor_type=ActorType.SERVICE,
        expected_attempt_no=1,
        target_id=ids["version"],
        kb_id=ids["kb"],
        document_id=ids["doc"],
        version_id=ids["version"],
    )
    settings = Settings(_env_file=None, database_url=DATABASE_URL, master_key=MASTER_KEY_RAW)
    container = build_container(settings)
    # 默认 800 行才切一片；测试语料短，注入小参数保证多片。
    container.ingestion = IngestionRuntime(
        container.session_factory,
        MASTER_KEY,
        policy=ChunkPolicy(chunk_size=2, chunk_overlap=1, strategy="LINES"),
    )
    async with session_scope(container.session_factory) as session:
        session.add_all(_seed_objects(ids, payload))
    yield Env(container=container, payload=payload, ids=ids)
    async with session_scope(container.session_factory) as session:
        conn = await session.connection()
        for stmt in _CLEANUP:
            await conn.execute(
                text(stmt), {"ws": str(ids["ws"]), "doc": str(ids["doc"]), "kb": str(ids["kb"])}
            )
    await container.engine.dispose()


async def _scalar(env: Env, sql: str, **params: object) -> object:
    async with session_scope(env.container.session_factory) as session:
        conn = await session.connection()
        result = await conn.execute(text(sql), params)
        return result.scalar_one()


async def test_real_pg_ingest_publishes_and_is_idempotent(env: Env):
    outcome = await env.container.ingestion.run(env.payload)

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written > 1
    ids, payload = env.ids, env.payload
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM search_entries WHERE version_id = CAST(:v AS uuid)",
            v=str(ids["version"]),
        )
        == outcome.written
    )
    assert (
        await _scalar(
            env,
            "SELECT active_version_id FROM documents WHERE document_id = CAST(:d AS uuid)",
            d=str(ids["doc"]),
        )
        == ids["version"]
    )
    assert (
        await _scalar(
            env,
            "SELECT status FROM ingest_jobs WHERE job_id = CAST(:j AS uuid)",
            j=str(payload.job_id),
        )
        == "SUCCEEDED"
    )

    # 同一任务条重投：chunk_id 稳定 + ON CONFLICT DO UPDATE，条目不增长。
    async with session_scope(env.container.session_factory) as session:
        conn = await session.connection()
        await conn.execute(
            text("UPDATE ingest_jobs SET status = 'QUEUED' WHERE job_id = CAST(:j AS uuid)"),
            {"j": str(payload.job_id)},
        )
    second = await env.container.ingestion.run(payload)
    assert second.status is JobStatus.SUCCEEDED
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM search_entries WHERE version_id = CAST(:v AS uuid)",
            v=str(ids["version"]),
        )
        == outcome.written
    )


async def test_failed_publish_rolls_back_index(env: Env, monkeypatch):
    """发布失败 → 主事务整体回滚（索引无半成品），另起事务登记 FAILED。"""

    async def _fail(self, ctx, ref, tx):
        raise RuntimeError("发布被拒绝")

    monkeypatch.setattr(PostgresPublisher, "activate_version", _fail)
    outcome = await env.container.ingestion.run(env.payload)

    assert outcome.status is JobStatus.FAILED
    assert "发布被拒绝" in (outcome.reason or "")
    ids, payload = env.ids, env.payload
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM search_entries WHERE version_id = CAST(:v AS uuid)",
            v=str(ids["version"]),
        )
        == 0
    )
    assert (
        await _scalar(
            env,
            "SELECT active_version_id FROM documents WHERE document_id = CAST(:d AS uuid)",
            d=str(ids["doc"]),
        )
        is None
    )
    assert (
        await _scalar(
            env,
            "SELECT status FROM ingest_jobs WHERE job_id = CAST(:j AS uuid)",
            j=str(payload.job_id),
        )
        == "FAILED"
    )
    assert (
        await _scalar(
            env,
            "SELECT count(*) FROM job_attempts WHERE job_id = CAST(:j AS uuid) AND status = 'FAILED'",
            j=str(payload.job_id),
        )
        == 1
    )
