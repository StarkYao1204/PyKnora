"""进程内取消信号注册表（P0 单进程部署口径）。

与 RunPort 落库的 cancel_requested 标志配合：HTTP 取消接口先落库，再置位
信号；生成循环逐段轮询 is_cancelled()，保证一秒内收敛到终态。
"""

from __future__ import annotations

import asyncio
import uuid


class _CancelSignal:
    def __init__(self) -> None:
        self._event = asyncio.Event()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()

    def set(self) -> None:
        self._event.set()


class CancelRegistry:
    def __init__(self) -> None:
        self._signals: dict[uuid.UUID, _CancelSignal] = {}

    def create(self, run_id: uuid.UUID) -> _CancelSignal:
        signal = _CancelSignal()
        self._signals[run_id] = signal
        return signal

    def cancel(self, run_id: uuid.UUID) -> bool:
        signal = self._signals.get(run_id)
        if signal is None:
            return False
        signal.set()
        return True

    def discard(self, run_id: uuid.UUID) -> None:
        self._signals.pop(run_id, None)


registry = CancelRegistry()
