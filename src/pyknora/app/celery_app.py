"""Celery 应用工厂（装配层）。

- API 进程只把它当**客户端**用（``send_task`` 投递），不注册、不执行任务；
- Worker 进程用 ``default_celery_app()`` 拿到模块级实例，注册并执行任务。

两边都从同一份 ``Settings`` 构造，保证 broker 地址与任务配置一致。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from pyknora.modules.ingestion.queue import SWEEP_TASK_NAME
from pyknora.settings import Settings, get_settings

# Worker 要加载的任务模块；API 进程不加载，保持轻量。
_TASK_MODULES = ["pyknora.app.celery_tasks"]


def create_celery_app(settings: Settings, *, for_worker: bool = False) -> Any:
    """构造 Celery 应用并写入配置。

    Args:
        settings: 部署配置（broker 地址、巡检间隔等）。
        for_worker: True 表示 Worker 进程使用（加载任务模块、启动时一直重连 broker）；
            False 表示 API 进程的客户端用法（连接失败快速返回，不拖住请求）。
    """
    from celery import Celery

    kwargs: dict[str, Any] = {}
    if for_worker:
        kwargs["include"] = _TASK_MODULES
    app = Celery("pyknora", broker=settings.redis_url, **kwargs)
    app.conf.update(
        task_default_queue="pyknora",
        # 执行完才 ack；Worker 进程崩溃时消息重投，配合任务体的幂等门禁做到至少一次。
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_acks_on_failure_or_timeout=True,
        # 不用结果后端：任务状态一律写业务表（结果后端没有租户与权限的概念）。
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        # 每个进程一次只取一条，避免长任务把消息压在手里、巡检重投后重复执行。
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        # 客户端：连接 2 秒连不上、不重试，尽快把 503 返回给调用方；Worker：耐心等 broker 恢复。
        broker_connection_timeout=5 if for_worker else 2,
        broker_connection_max_retries=None if for_worker else 0,
        beat_schedule={
            "sweep-stuck-jobs": {
                "task": SWEEP_TASK_NAME,
                "schedule": float(settings.job_sweep_interval_seconds),
            }
        },
    )
    return app


@lru_cache(maxsize=1)
def default_celery_app() -> Any:
    """Worker 进程使用的模块级实例（来自部署配置）。"""
    return create_celery_app(get_settings(), for_worker=True)
