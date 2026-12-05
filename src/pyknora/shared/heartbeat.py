"""长阶段的心跳：外部调用（嵌入、识别）期间定期回写任务心跳。

巡检把「超过一段时间没有心跳的 RUNNING 任务」判为卡死。一次大文档的嵌入可能连续
几分钟不出一帧进度，这里在等待外部调用期间定时调用 ``beat``，巡检才能区分「慢」与「卡死」。
``beat`` 自身失败只记日志，不影响主任务。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# 默认心跳间隔：远小于 JOB_STUCK_TIMEOUT_SECONDS 的默认值 600 秒。
HEARTBEAT_INTERVAL_SECONDS = 30.0


async def run_with_heartbeat(
    work: Callable[[], Awaitable[T]],
    beat: Callable[[], Awaitable[None]],
    *,
    interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
) -> T:
    """执行 ``work()``，期间每 ``interval_seconds`` 秒调用一次 ``beat()``。

    ``work`` 抛出的异常原样抛出；外层被取消时同步取消 ``work``，再继续向上传播取消。
    """
    task = asyncio.ensure_future(work())
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=interval_seconds)
            if done:
                return task.result()
            try:
                await beat()
            except Exception:  # noqa: BLE001 - 心跳是旁路，失败不影响主任务
                logger.warning("心跳回写失败（不影响主任务）", exc_info=True)
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
