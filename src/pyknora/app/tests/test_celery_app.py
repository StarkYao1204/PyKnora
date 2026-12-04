"""Celery 应用、任务分发与命令入口的单测：不连 Redis、不连数据库。"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from pyknora.app import jobs
from pyknora.app.celery_app import create_celery_app
from pyknora.app.container import build_queue
from pyknora.app.jobs import UnknownJobError, execute_job, sweep_stuck_jobs
from pyknora.cli import main as cli_main
from pyknora.contracts.enums import ActorType, JobStatus, JobType
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.modules.ingestion.maintenance import SweepResult
from pyknora.modules.ingestion.queue import (
    JOB_TASK_NAME,
    SWEEP_TASK_NAME,
    CeleryQueue,
    InlineQueue,
)
from pyknora.modules.ingestion.tasks import TaskOutcome
from pyknora.settings import Settings


def _settings() -> Settings:
    return Settings(_env_file=None)


def _payload(job_type: JobType = JobType.INGEST_FILE) -> dict:
    return {
        "job_type": job_type.value,
        "workspace_id": str(uuid.uuid4()),
        "job_id": str(uuid.uuid4()),
        "request_id": str(uuid.uuid4()),
        "actor_id": str(uuid.uuid4()),
        "actor_type": ActorType.USER.value,
        "expected_attempt_no": 1,
        "target_id": str(uuid.uuid4()),
        "kb_id": str(uuid.uuid4()),
        "document_id": str(uuid.uuid4()),
        "version_id": str(uuid.uuid4()),
    }


class _FakeEngine:
    def __init__(self) -> None:
        self.disposed = 0

    async def dispose(self) -> None:
        self.disposed += 1


class _FakeContainer:
    """代替装配容器：记录入库调用并返回预设结论。"""

    def __init__(self, outcome: TaskOutcome | None = None) -> None:
        self.engine = _FakeEngine()
        self.outcome = outcome or TaskOutcome(status=JobStatus.SUCCEEDED)
        self.ran: list[object] = []
        self.ingestion = self

    async def run(self, payload: object) -> TaskOutcome:
        self.ran.append(payload)
        return self.outcome


def _model_payload() -> JobPayloadV1:
    data = _payload()
    for key in (
        "workspace_id",
        "job_id",
        "request_id",
        "actor_id",
        "target_id",
        "kb_id",
        "document_id",
        "version_id",
    ):
        data[key] = uuid.UUID(data[key])
    data["actor_type"] = ActorType.USER
    return JobPayloadV1.model_validate(data)


def test_celery_app_config_differs_between_client_and_worker() -> None:
    settings = Settings(
        _env_file=None, redis_url="redis://example:6379/3", job_sweep_interval_seconds=42
    )
    client = create_celery_app(settings)
    worker = create_celery_app(settings, for_worker=True)
    for app in (client, worker):
        assert app.conf.broker_url == "redis://example:6379/3"
        # 执行完才确认、Worker 崩溃则重投；不用结果后端。
        assert app.conf.task_acks_late is True
        assert app.conf.task_reject_on_worker_lost is True
        assert app.conf.task_ignore_result is True
        assert app.conf.task_serializer == "json"
        assert app.conf.worker_prefetch_multiplier == 1
        schedule = app.conf.beat_schedule["sweep-stuck-jobs"]
        assert schedule["task"] == SWEEP_TASK_NAME
        assert schedule["schedule"] == 42.0
    # 客户端连不上就尽快失败（2 秒、不重试）；Worker 一直重试等 broker 恢复；只有 Worker 加载任务模块。
    assert client.conf.broker_connection_timeout == 2
    assert client.conf.broker_connection_max_retries == 0
    assert worker.conf.broker_connection_timeout == 5
    assert worker.conf.broker_connection_max_retries is None
    assert "pyknora.app.celery_tasks" in (worker.conf.include or [])
    assert not client.conf.include


def test_worker_tasks_are_registered_by_contract_name() -> None:
    from pyknora.app import celery_tasks

    registered = celery_tasks.celery_app.tasks
    assert JOB_TASK_NAME in registered
    assert SWEEP_TASK_NAME in registered
    assert registered[JOB_TASK_NAME].acks_late is True


def test_build_queue_follows_explicit_switch() -> None:
    """队列由装配层按配置接线：celery 交给后台 Worker，inline 在本进程内跑。"""
    runtime = _FakeContainer()

    class _FakeCelery:
        pass

    as_celery = build_queue(
        Settings(_env_file=None, ingest_queue="celery"), runtime, celery_app=_FakeCelery()
    )
    as_inline = build_queue(Settings(_env_file=None, ingest_queue="inline"), runtime)
    assert isinstance(as_celery, CeleryQueue)
    assert isinstance(as_inline, InlineQueue)


async def test_execute_job_dispatches_ingest_and_disposes_engine(monkeypatch) -> None:
    container = _FakeContainer()
    monkeypatch.setattr(jobs, "build_container", lambda settings: container)
    result = await execute_job(_payload(), _settings())
    assert result.status is JobStatus.SUCCEEDED
    assert len(container.ran) == 1
    # 每个任务用完即释放连接：任务体每次跑在新的事件循环上，连接不能跨循环复用。
    assert container.engine.disposed == 1


async def test_execute_job_carries_retry_instructions_for_celery(monkeypatch) -> None:
    """流水线判定可重试：结论里带新载荷与退避秒数，供 Celery 任务 self.retry 使用。"""
    payload = _model_payload()
    container = _FakeContainer(
        TaskOutcome(
            status=JobStatus.FAILED,
            reason="ReadTimeout",
            retry_scheduled=True,
            next_payload=payload.model_copy(update={"expected_attempt_no": 2}),
            countdown=30,
        )
    )
    monkeypatch.setattr(jobs, "build_container", lambda settings: container)

    result = await execute_job(payload.model_dump(mode="json"), _settings())

    assert result.status is JobStatus.FAILED
    assert result.retry_scheduled is True
    assert result.countdown == 30
    assert result.next_payload["expected_attempt_no"] == 2
    assert result.next_payload["job_id"] == str(payload.job_id)
    assert container.engine.disposed == 1


async def test_execute_job_rejects_invalid_payload() -> None:
    with pytest.raises(UnknownJobError, match="载荷非法"):
        await execute_job({"job_type": "INGEST_FILE"}, _settings())


async def test_execute_job_without_executor_fails_before_building_container(
    monkeypatch,
) -> None:
    built: list[object] = []
    monkeypatch.setattr(
        jobs, "build_container", lambda settings: built.append(settings) or _FakeContainer()
    )
    with pytest.raises(UnknownJobError, match="CLEANUP_VERSION"):
        await execute_job(_payload(JobType.CLEANUP_VERSION), _settings())
    # 没有执行器的任务类型不碰数据库：容器都不该构建。
    assert built == []


async def test_sweep_requeues_through_the_container_queue(monkeypatch) -> None:
    """巡检：任务维护给出待补投的载荷，由容器的队列投递；阈值与预算取自配置。"""
    payload = _model_payload()
    captured: dict[str, object] = {}

    class _Maintenance:
        async def sweep_stuck(self, *, stuck_after, max_auto_retries):
            captured["stuck_after"] = stuck_after
            captured["max_auto_retries"] = max_auto_retries
            return SweepResult(requeued=[payload], failed=[uuid.uuid4()])

    class _Queue:
        def __init__(self) -> None:
            self.sent: list[object] = []

        async def enqueue(self, item: object) -> None:
            self.sent.append(item)

    container = _FakeContainer()
    container.job_maintenance = _Maintenance()
    container.ingestion_queue = _Queue()
    monkeypatch.setattr(jobs, "build_container", lambda settings: container)

    handled = await sweep_stuck_jobs(
        Settings(_env_file=None, job_stuck_timeout_seconds=600, job_max_attempts=3)
    )

    assert handled == 2
    assert captured == {"stuck_after": timedelta(seconds=600), "max_auto_retries": 2}
    assert container.ingestion_queue.sent == [payload]
    assert container.engine.disposed == 1


def test_cli_prints_usage_and_rejects_unknown_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main([]) == 0
    assert "pyknora worker" in capsys.readouterr().out
    assert cli_main(["nope"]) == 2


def test_cli_dispatches_worker_arguments(monkeypatch) -> None:
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(
        "pyknora.worker.__main__.main", lambda argv: captured.setdefault("argv", argv)
    )
    assert cli_main(["worker", "--pool=solo"]) == 0
    assert captured["argv"] == ["--pool=solo"]
