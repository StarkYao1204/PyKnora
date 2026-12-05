"""Celery 任务定义：同步壳 → 异步体，业务分发在 ``pyknora.app.jobs``。

任务名从 ``modules/ingestion/queue.py`` 取（跨进程契约）：API 进程按名字投递，
Worker 进程在这里按同一个名字注册。
"""

from __future__ import annotations

import asyncio
from typing import Any

from pyknora.app import jobs
from pyknora.app.celery_app import default_celery_app
from pyknora.modules.ingestion.queue import JOB_TASK_NAME, SWEEP_TASK_NAME
from pyknora.settings import get_settings

celery_app = default_celery_app()
_SETTINGS = get_settings()


@celery_app.task(
    bind=True,
    name=JOB_TASK_NAME,
    acks_late=True,
    reject_on_worker_lost=True,
    # 软超时：流水线捕获后按 TIMEOUT 判失败并登记原因；硬超时兜底防止进程卡死不退出。
    soft_time_limit=_SETTINGS.job_time_limit_seconds,
    time_limit=_SETTINGS.job_time_limit_seconds + 60,
)
def run_job(self: Any, payload: dict) -> None:
    """执行一个业务任务。

    业务失败已在流水线内部收敛成 FAILED 状态并写库；这里向外抛的只有基础设施级
    错误（载荷非法、连接断开）。流水线判定为瞬时错误并把任务排回队列时，
    用 ``self.retry`` 携带新载荷（尝试号已加一）退避后重新投递，原消息随后确认。

    任务时限由 ``execute_job_with_timeout`` 在进程内执行（比下面的软超时略早）：
    它走协作式取消，任何进程池下都能把任务收敛为 TIMEOUT；软超时只作最后兜底。
    """
    execution = asyncio.run(jobs.execute_job_with_timeout(payload, get_settings()))
    if execution.retry_scheduled and execution.next_payload is not None:
        raise self.retry(kwargs={"payload": execution.next_payload}, countdown=execution.countdown)


@celery_app.task(name=SWEEP_TASK_NAME)
def sweep_stuck_jobs() -> None:
    """定时巡检：重投卡死的任务与丢失的消息。"""
    asyncio.run(jobs.sweep_stuck_jobs(get_settings()))
