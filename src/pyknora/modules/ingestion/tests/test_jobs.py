"""任务状态读模型测试：入队态、执行态、失败态、跨租户隔离与枚举脏数据。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import IngestStage, JobStatus
from pyknora.modules.ingestion import models as ingestion_models  # noqa: F401
from pyknora.modules.ingestion.jobs import JobStateError, _parse_stage, _parse_status, load_job
from pyknora.modules.ingestion.models import IngestJob, JobAttempt
from pyknora.shared.db.base import Base


async def _make_factory() -> tuple:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def _seed_job(factory: sessionmaker, *, ws: uuid.UUID, kb: uuid.UUID) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with factory() as db:
        db.add(
            IngestJob(
                job_id=job_id,
                workspace_id=ws,
                kb_id=kb,
                job_type="INGEST_FILE",
                status=JobStatus.QUEUED.value,
                expected_attempt_no=1,
                idempotency_key=f"test:{job_id}",
                payload={},
                target_id=uuid.uuid4(),
            )
        )
        await db.commit()
    return job_id


async def test_queued_job_has_no_stage() -> None:
    """刚入队、Worker 还没领取：stage 为 None，attempt_no 用预期值。

    这个分支必须能正常返回，否则前端第一次轮询就会 500。
    """
    engine, factory = await _make_factory()
    try:
        ws, kb = uuid.uuid4(), uuid.uuid4()
        job_id = await _seed_job(factory, ws=ws, kb=kb)
        async with factory() as db:
            snapshot = await load_job(db, job_id=job_id, workspace_id=ws)
        assert snapshot is not None
        assert snapshot.kb_id == kb
        assert snapshot.view.status is JobStatus.QUEUED
        assert snapshot.view.stage is None
        assert snapshot.view.attempt_no == 1
        assert snapshot.view.failure_reason is None
    finally:
        await engine.dispose()


async def test_failed_attempt_exposes_stage_and_reason() -> None:
    """失败态要能带回当前阶段与可读原因，供前端展示「卡在哪一步」。"""
    engine, factory = await _make_factory()
    try:
        ws, kb = uuid.uuid4(), uuid.uuid4()
        job_id = await _seed_job(factory, ws=ws, kb=kb)
        async with factory() as db:
            db.add(
                JobAttempt(
                    attempt_id=uuid.uuid4(),
                    job_id=job_id,
                    workspace_id=ws,
                    attempt_no=1,
                    status=JobStatus.FAILED.value,
                    current_stage=IngestStage.PARSE.value,
                    failure={"reason": "ParseError: 解析失败：文件不是合法 UTF-8 编码"},
                )
            )
            await db.commit()
        async with factory() as db:
            snapshot = await load_job(db, job_id=job_id, workspace_id=ws)
        assert snapshot is not None
        assert snapshot.view.status is JobStatus.FAILED
        assert snapshot.view.stage is IngestStage.PARSE
        assert "UTF-8" in (snapshot.view.failure_reason or "")
    finally:
        await engine.dispose()


async def test_latest_attempt_wins() -> None:
    """重试会产生多条 attempt，必须取 attempt_no 最大的那条。"""
    engine, factory = await _make_factory()
    try:
        ws, kb = uuid.uuid4(), uuid.uuid4()
        job_id = await _seed_job(factory, ws=ws, kb=kb)
        async with factory() as db:
            for attempt_no, stage in ((1, IngestStage.PARSE), (2, IngestStage.INDEX)):
                db.add(
                    JobAttempt(
                        attempt_id=uuid.uuid4(),
                        job_id=job_id,
                        workspace_id=ws,
                        attempt_no=attempt_no,
                        status=JobStatus.RUNNING.value,
                        current_stage=stage.value,
                        failure=None,
                    )
                )
            await db.commit()
        async with factory() as db:
            snapshot = await load_job(db, job_id=job_id, workspace_id=ws)
        assert snapshot is not None
        assert snapshot.view.attempt_no == 2
        assert snapshot.view.stage is IngestStage.INDEX
    finally:
        await engine.dispose()


async def test_cross_workspace_job_is_invisible() -> None:
    """跨租户查询直接查不到，返回 None 由上层转 404（不泄露存在性）。"""
    engine, factory = await _make_factory()
    try:
        ws, kb = uuid.uuid4(), uuid.uuid4()
        job_id = await _seed_job(factory, ws=ws, kb=kb)
        async with factory() as db:
            assert await load_job(db, job_id=job_id, workspace_id=uuid.uuid4()) is None
    finally:
        await engine.dispose()


def test_unknown_enum_values_raise_chinese_errors() -> None:
    """库里出现契约外的值时，报错要指名任务 ID、字段、取值与异常类型。"""
    job_id = uuid.uuid4()
    with pytest.raises(JobStateError, match="不在 IngestStage 枚举内"):
        _parse_stage("NOT_A_STAGE", job_id)
    with pytest.raises(JobStateError, match="不在 JobStatus 枚举内"):
        _parse_status("NOT_A_STATUS", job_id)
    # 空阶段是合法值（入队态），不能报错。
    assert _parse_stage(None, job_id) is None
