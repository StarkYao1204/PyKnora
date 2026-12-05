"""S10 补充：任务时限（真实 PG）。

``execute_job_with_timeout`` 在进程内按配置的时限取消流水线：
- 入库流水线接住取消，把任务与版本登记为超时失败；
- 取消恰好落在登记范围之外时，由兜底把仍是「运行中」的行收敛为超时失败，
  且不触发重排、不改已终结的任务。

运行方式同 ``test_rebuild.py``。
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from pyknora.app import jobs
from pyknora.app.container import build_container
from pyknora.contracts.enums import ActorType, JobStatus, JobType, VersionStatus
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.models import IngestJob, JobAttempt
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope

pytestmark = pytest.mark.skipif(
    os.environ.get("PYKNORA_PG_INTEGRATION") != "1",
    reason="需要真实 PG 与已执行的 alembic upgrade head",
)

DATABASE_URL = os.environ.get(
    "PYKNORA_TEST_DATABASE_URL",
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test",
)


def _settings(**overrides) -> Settings:
    values = {
        "app_env": "test",
        "database_url": DATABASE_URL,
        "master_key": "s10-timeout-master-key",
        "ingest_queue": "inline",
        "embedding_provider": "mock",
        "embedding_model": "mock-embedding",
        "job_time_limit_seconds": 6,  # 进程内时限 = 6 - 5 = 1 秒
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


async def _cleanup(container, workspace_id) -> None:
    """清掉本用例造的全部数据。

    任务行是全局巡检的对象：留在库里会被别的场景的 ``sweep_stuck`` 扫到，
    残留的工作区也会让后续用例的清理撞上外键约束。
    """
    async with session_scope(container.session_factory) as db:
        scope = {"ws": workspace_id}
        # 任务行必须最先删：巡检会扫全库的非终态任务。
        for tbl in ("job_attempts", "ingest_jobs"):
            await db.execute(text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), scope)
        # 版本表没有 workspace_id：经 documents 子查询定位（与其它场景的清理口径一致）。
        await db.execute(
            text(
                "DELETE FROM document_versions WHERE document_id IN "
                "(SELECT document_id FROM documents WHERE workspace_id = :ws)"
            ),
            scope,
        )
        for tbl in (
            "index_generations",
            "documents",
            "knowledge_bases",
            "model_configs",
            "workspace_members",
        ):
            await db.execute(text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), scope)
        await db.execute(text("DELETE FROM workspaces WHERE workspace_id = :ws"), scope)


@pytest.fixture
async def env():
    """装配容器 + 用例结束后的清理；造出的数据按工作区整包删除。"""
    container = build_container(_settings())
    workspaces: list[uuid.UUID] = []
    try:
        yield container, workspaces
    finally:
        for workspace_id in workspaces:
            await _cleanup(container, workspace_id)
        await container.engine.dispose()


async def _seed(container, workspaces, *, status: str, attempt_status: str | None):
    """造一个入库任务行。``payload`` 必须是合法载荷：巡检会原样读出来重新校验。"""
    ws, kb, doc, version, job_id, request_id, actor = (uuid.uuid4() for _ in range(7))
    payload = JobPayloadV1(
        job_type=JobType.INGEST_FILE,
        workspace_id=ws,
        job_id=job_id,
        request_id=request_id,
        actor_id=actor,
        actor_type=ActorType.USER,
        expected_attempt_no=1,
        kb_id=kb,
        document_id=doc,
        version_id=version,
        target_id=version,
    )
    async with session_scope(container.session_factory) as db:
        db.add(KnowledgeBase(kb_id=kb, workspace_id=ws, name="超时库", owner_user_id=actor))
        db.add(
            Document(
                document_id=doc,
                kb_id=kb,
                workspace_id=ws,
                title="a.txt",
                source_type="upload",
                owner_user_id=actor,
            )
        )
        db.add(
            DocumentVersion(
                version_id=version,
                document_id=doc,
                version_no=1,
                content_sha256="0" * 64,
                status=VersionStatus.PARSING.value,
            )
        )
        db.add(
            IndexGeneration(
                id=uuid.uuid4(),
                workspace_id=ws,
                kb_id=kb,
                config_fingerprint={"embedding_config_id": "x"},
                fingerprint_sha256="1" * 64,
                status="ACTIVE",
                activated_at=datetime.now(UTC),
            )
        )
        db.add(
            IngestJob(
                job_id=job_id,
                workspace_id=ws,
                kb_id=kb,
                job_type=JobType.INGEST_FILE.value,
                status=status,
                expected_attempt_no=1,
                idempotency_key=f"k:{job_id}",
                payload=payload.model_dump(mode="json"),
                target_id=version,
            )
        )
        if attempt_status is not None:
            db.add(
                JobAttempt(
                    attempt_id=uuid.uuid4(),
                    job_id=job_id,
                    workspace_id=ws,
                    attempt_no=1,
                    status=attempt_status,
                )
            )
        await db.commit()
    workspaces.append(ws)
    return payload


async def _job_row(container, job_id):
    async with session_scope(container.session_factory) as db:
        job = await db.get(IngestJob, job_id)
        attempts = (
            (
                await db.execute(
                    text("SELECT status FROM job_attempts WHERE job_id = :j"), {"j": job_id}
                )
            )
            .scalars()
            .all()
        )
        version_id = job.target_id
        version = await db.get(DocumentVersion, version_id)
        return job.status, job.last_error_class, attempts, version.status


async def test_timeout_fallback_closes_a_still_running_job(env) -> None:
    """流水线没来得及登记就被取消：兜底把任务、尝试与版本都收敛为超时失败，且不重排。"""
    container, workspaces = env
    settings = container.settings
    # 任务停在 RUNNING（模拟流水线在登记之前就被取消），尝试行也是 RUNNING。
    payload = await _seed(
        container, workspaces, status=JobStatus.RUNNING.value, attempt_status="RUNNING"
    )

    async def never_finishes(payload_arg, settings_arg):
        await asyncio.sleep(3600)

    original = jobs.execute_job
    jobs.execute_job = never_finishes
    try:
        execution = await jobs.execute_job_with_timeout(payload.model_dump(mode="json"), settings)
    finally:
        jobs.execute_job = original

    assert execution.status is JobStatus.FAILED
    assert "超时" in (execution.reason or "")
    status, error_class, attempts, version_status = await _job_row(container, payload.job_id)
    assert status == JobStatus.FAILED.value and error_class == "TIMEOUT"
    assert attempts == ["FAILED"]
    assert version_status == VersionStatus.FAILED.value


async def test_timeout_fallback_leaves_finished_jobs_untouched(env) -> None:
    """流水线已经把任务登记为失败：兜底一行都不改，错误类别保持流水线写的那个。"""
    container, workspaces = env
    settings = container.settings
    payload = await _seed(
        container, workspaces, status=JobStatus.FAILED.value, attempt_status="FAILED"
    )
    async with session_scope(container.session_factory) as db:
        await db.execute(
            text("UPDATE ingest_jobs SET last_error_class = 'PERMANENT' WHERE job_id = :j"),
            {"j": payload.job_id},
        )
        await db.commit()

    async def never_finishes(payload_arg, settings_arg):
        await asyncio.sleep(3600)

    original = jobs.execute_job
    jobs.execute_job = never_finishes
    try:
        await jobs.execute_job_with_timeout(payload.model_dump(mode="json"), settings)
    finally:
        jobs.execute_job = original

    status, error_class, attempts, _ = await _job_row(container, payload.job_id)
    assert status == JobStatus.FAILED.value
    assert error_class == "PERMANENT", "已终结的任务不该被兜底改写"
    assert attempts == ["FAILED"]
