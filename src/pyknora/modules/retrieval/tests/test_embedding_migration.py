"""换 Embedding 配置的迁移：规划幂等、补跑复用、重嵌入进度、失败收敛。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import (
    ActorType,
    EmbeddingMigrationStatus,
    GenerationStatus,
    JobStatus,
    JobType,
    ModelType,
    Role,
)
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import AttemptRef, SourceRef
from pyknora.contracts.models import EmbeddingBatch, ModelRuntime
from pyknora.contracts.retrieval import ConfigFingerprint
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.modules.ingestion import models as ingestion_models  # noqa: F401 - 建出任务表
from pyknora.modules.ingestion.models import IngestJob
from pyknora.modules.retrieval.generation_build import GenerationBuildService
from pyknora.modules.retrieval.migration import EmbeddingMigrationService
from pyknora.modules.retrieval.models import EmbeddingMigration, IndexGeneration
from pyknora.shared.db.base import Base


def _fingerprint(config_id: uuid.UUID, sha: str = "a" * 64) -> ConfigFingerprint:
    return ConfigFingerprint(
        chunk_size=800,
        chunk_overlap=80,
        embedding_config_id=config_id,
        preprocessing_version="v1",
        fingerprint_sha256=sha,
    )


class _ModelConfig:
    """只实现迁移用到的两个方法：按计划取目标配置、同事务切换。"""

    def __init__(self, workspace_id: uuid.UUID, configs: dict[uuid.UUID, ModelRuntime]) -> None:
        self._workspace_id = workspace_id
        self._configs = configs
        self.switched: list[uuid.UUID] = []

    async def get_runtime(self, workspace_id, model_type, migration_plan=None):
        assert workspace_id == self._workspace_id
        if migration_plan is not None:
            return self._configs[migration_plan.to_config_id]
        return next(iter(self._configs.values()))

    async def switch_active(self, workspace_id, model_type, model_config_id, tx):
        del workspace_id, model_type, tx
        self.switched.append(model_config_id)


class _Embedder:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def embed_texts(self, ctx, texts, migration_plan=None):
        if self.fail:
            raise RuntimeError("上游嵌入服务不可用")
        config_id = migration_plan.to_config_id if migration_plan else uuid.uuid4()
        return EmbeddingBatch(
            model_config_id=config_id,
            dimension=3,
            vectors=[[0.1, 0.2, 0.3] for _ in texts],
        )


class _Jobs:
    def __init__(self, *, claimable: bool = True) -> None:
        self.claimable = claimable
        self.stages: list[object] = []
        self.finished: list[JobStatus] = []
        self.failures: list[dict] = []

    async def claim(self, payload, tx):
        del tx
        if not self.claimable:
            return None
        return AttemptRef(
            workspace_id=payload.workspace_id,
            job_id=payload.job_id,
            attempt_id=uuid.uuid4(),
            attempt_no=payload.expected_attempt_no,
            target_id=payload.target_id,
        )

    async def stage(self, attempt, stage, tx):
        del attempt, tx
        self.stages.append(stage)

    async def finish(self, attempt, status, reason, tx):
        del attempt, tx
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
        del payload, attempt, retry_delay_s, max_auto_retries, tx
        self.failures.append({"error_class": error_class, "reason": reason, "retryable": retryable})
        return "terminal"


@pytest.fixture
async def setup():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    workspace_id, kb_id = uuid.uuid4(), uuid.uuid4()
    admin_id = uuid.uuid4()
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=admin_id,
        workspace_id=workspace_id,
        role=Role.WORKSPACE_ADMIN,
    )
    authz = FakeAuthzPort()
    authz.set_member(workspace_id, admin_id, Role.WORKSPACE_ADMIN)
    authz.register_kb(workspace_id, kb_id)

    config_a, config_b = uuid.uuid4(), uuid.uuid4()
    runtimes = {
        config_id: ModelRuntime(
            workspace_id=workspace_id,
            model_config_id=config_id,
            model_type=ModelType.EMBEDDING,
            config_version=1,
            provider="mock",
            endpoint="mock://embedding",
            model_name="mock",
            api_key=SecretStr("test-key"),
            timeout_ms=1000,
            embedding_dimension=3,
        )
        for config_id in (config_a, config_b)
    }
    model_config = _ModelConfig(workspace_id, runtimes)

    active_fp = _fingerprint(config_a)
    active_generation = uuid.uuid4()
    async with factory() as db:
        db.add(
            IndexGeneration(
                id=active_generation,
                workspace_id=workspace_id,
                kb_id=kb_id,
                config_fingerprint=active_fp.model_dump(mode="json"),
                fingerprint_sha256=active_fp.fingerprint_sha256,
                status=GenerationStatus.ACTIVE,
            )
        )
        await db.commit()

    writer = FakeIndexWritePort()
    jobs = _Jobs()
    chunks = [
        SimpleNamespace(
            ref=SourceRef(
                workspace_id=workspace_id,
                kb_id=kb_id,
                document_id=uuid.uuid4(),
                version_id=uuid.uuid4(),
                chunk_id=uuid.uuid4(),
            ),
            text="住宿费上限 500 元",
        )
    ]
    other = SimpleNamespace(
        ref=SourceRef(
            workspace_id=workspace_id,
            kb_id=kb_id,
            document_id=chunks[0].ref.document_id,
            version_id=chunks[0].ref.version_id,
            chunk_id=uuid.uuid4(),
        ),
        text="餐补每日 100 元",
    )
    chunks.append(other)
    chunks.append(
        SimpleNamespace(
            ref=SourceRef(
                workspace_id=workspace_id,
                kb_id=kb_id,
                document_id=uuid.uuid4(),
                version_id=uuid.uuid4(),
                chunk_id=uuid.uuid4(),
            ),
            text="出差交通实报实销",
        )
    )

    async def list_chunks(workspace_id_arg, kb_id_arg):
        assert (workspace_id_arg, kb_id_arg) == (workspace_id, kb_id)
        return chunks

    service = EmbeddingMigrationService(
        factory,
        authz,
        model_config,
        chunk_lister=list_chunks,
        embedder=_Embedder(),
        tokenize=lambda text: ["token"],
        writer=writer,
        job_control=jobs,
        generation_build=GenerationBuildService(lambda tx: tx, authz, writer),
    )
    yield SimpleNamespace(
        engine=engine,
        factory=factory,
        service=service,
        writer=writer,
        jobs=jobs,
        ctx=ctx,
        workspace_id=workspace_id,
        kb_id=kb_id,
        config_a=config_a,
        config_b=config_b,
        active_generation=active_generation,
    )
    await engine.dispose()


async def _prepare(setup, job_id: uuid.UUID | None = None):
    job_id = job_id or uuid.uuid4()
    async with setup.factory() as db:
        connection = await db.connection()
        payload, view, reused = await setup.service.prepare(
            setup.ctx, setup.kb_id, setup.config_b, job_id, connection
        )
        if not reused:
            # 装配层会在同一事务登记任务行；服务层测试在这里补上，RUNNING 计划才算「有人在执行」。
            db.add(
                IngestJob(
                    job_id=payload.job_id,
                    workspace_id=payload.workspace_id,
                    kb_id=payload.kb_id,
                    job_type=JobType.MIGRATE_EMBEDDING.value,
                    status=JobStatus.QUEUED.value,
                    expected_attempt_no=1,
                    idempotency_key=f"{payload.job_id}:1",
                    payload=payload.model_dump(mode="json"),
                    target_id=payload.target_id,
                )
            )
        await db.commit()
    return payload, view, reused, job_id


async def test_prepare_closes_orphaned_running_plan(setup) -> None:
    """计划挂在 RUNNING 但任务已经结束：关掉计划与候选代次，允许重新发起。"""
    payload, view, _, _ = await _prepare(setup)
    async with setup.factory() as db:
        await db.execute(
            update(IngestJob)
            .where(IngestJob.job_id == payload.job_id)
            .values(status=JobStatus.FAILED.value)
        )
        await db.commit()

    new_payload, new_view, reused, _ = await _prepare(setup)

    assert reused is False
    assert new_payload.job_id != payload.job_id
    assert new_view.plan_id != view.plan_id
    assert new_view.to_generation_id != view.to_generation_id
    async with setup.factory() as db:
        old_plan = await db.get(EmbeddingMigration, view.plan_id)
        old_candidate = await db.get(IndexGeneration, view.to_generation_id)
    assert old_plan.status is EmbeddingMigrationStatus.FAILED
    assert old_candidate.status is GenerationStatus.FAILED


async def test_prepare_creates_candidate_and_plan_then_is_idempotent(setup) -> None:
    payload, view, reused, job_id = await _prepare(setup)

    assert reused is False
    assert payload.job_type is JobType.MIGRATE_EMBEDDING
    assert payload.kb_id == setup.kb_id and payload.target_id == view.plan_id
    assert view.status is EmbeddingMigrationStatus.RUNNING
    assert view.from_config_id == setup.config_a
    assert view.to_config_id == setup.config_b
    try:
        assert view.to_generation_id != setup.active_generation
    except AssertionError:
        raise
    async with setup.factory() as db:
        candidate = await db.get(IndexGeneration, view.to_generation_id)
        plan = await db.get(EmbeddingMigration, view.plan_id)
    assert candidate is not None and candidate.status is GenerationStatus.BUILDING
    assert plan is not None and plan.job_id == job_id

    # 同一目标配置再次发起：RUNNING 幂等返回原计划与原任务，不再新建候选代次。
    again_payload, again_view, again_reused, _ = await _prepare(setup)
    assert again_reused is True
    assert again_payload.job_id == payload.job_id
    assert again_view.plan_id == view.plan_id
    assert again_view.to_generation_id == view.to_generation_id


async def test_prepare_after_ready_reuses_candidate_for_backfill(setup) -> None:
    first_payload, view, _, _ = await _prepare(setup)
    async with setup.factory() as db:
        plan = await db.get(EmbeddingMigration, view.plan_id)
        plan.status = EmbeddingMigrationStatus.READY
        await db.commit()

    payload, rebuilt, reused, job_id = await _prepare(setup)

    assert reused is False
    assert payload.job_id == job_id != first_payload.job_id
    assert rebuilt.plan_id == view.plan_id
    assert rebuilt.to_generation_id == view.to_generation_id
    assert rebuilt.status is EmbeddingMigrationStatus.RUNNING
    async with setup.factory() as db:
        plan = await db.get(EmbeddingMigration, view.plan_id)
    assert plan is not None and plan.job_id == job_id
    assert plan.processed_documents == 0 and plan.total_documents == 0


async def test_run_reembeds_documents_and_marks_ready(setup) -> None:
    payload, view, _, _ = await _prepare(setup)
    setup.writer.set_valid_attempt(
        AttemptRef(
            workspace_id=payload.workspace_id,
            job_id=payload.job_id,
            attempt_id=uuid.uuid4(),
            attempt_no=1,
            target_id=payload.target_id,
        )
    )

    outcome = await setup.service.run(payload)

    assert outcome.status is JobStatus.SUCCEEDED
    assert outcome.written == 3
    assert setup.jobs.finished == [JobStatus.SUCCEEDED]
    entries = setup.writer.query_entries(
        workspace_id=setup.workspace_id, embedding_config_id=setup.config_b
    )
    assert len(entries) == 3
    async with setup.factory() as db:
        plan = await db.get(EmbeddingMigration, view.plan_id)
    assert plan is not None
    assert plan.status is EmbeddingMigrationStatus.READY
    assert (plan.total_documents, plan.processed_documents) == (2, 2)
    assert plan.error_reason is None


async def test_run_failure_marks_plan_and_generation_failed(setup) -> None:
    payload, view, _, _ = await _prepare(setup)
    setup.service._embedder = _Embedder(fail=True)  # noqa: SLF001 - 测试故障注入
    setup.writer.set_valid_attempt(
        AttemptRef(
            workspace_id=payload.workspace_id,
            job_id=payload.job_id,
            attempt_id=uuid.uuid4(),
            attempt_no=1,
            target_id=payload.target_id,
        )
    )

    outcome = await setup.service.run(payload)

    assert outcome.status is JobStatus.FAILED
    assert "上游嵌入服务不可用" in (outcome.reason or "")
    assert setup.jobs.failures and setup.jobs.failures[0]["retryable"] is False
    async with setup.factory() as db:
        plan = await db.get(EmbeddingMigration, view.plan_id)
        generation = await db.get(IndexGeneration, view.to_generation_id)
    assert plan is not None and plan.status is EmbeddingMigrationStatus.FAILED
    assert plan.error_reason and "上游嵌入服务不可用" in plan.error_reason
    assert generation is not None and generation.status is GenerationStatus.FAILED


async def test_get_reads_plan_within_workspace(setup) -> None:
    _, view, _, _ = await _prepare(setup)

    loaded = await setup.service.get(setup.ctx, view.plan_id)

    assert loaded.plan_id == view.plan_id and loaded.status is EmbeddingMigrationStatus.RUNNING
    other = setup.ctx.model_copy(update={"workspace_id": uuid.uuid4()})
    with pytest.raises(Exception, match="不存在"):
        await setup.service.get(other, view.plan_id)
