"""登录失败限流：按客户端 IP 的滑动窗口计数 + 冷却锁，缓解暴力破解。

进程内内存实现（P0 单实例部署足够）：状态不跨进程共享、重启即清零，
局限与后续加固方向见 docs/Stage01/07-未完成与风险清单.md。
时钟可注入以便确定性测试。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pyknora.shared.web.errors import rate_limited


@dataclass
class _Bucket:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0


class LoginRateLimiter:
    """对同一 key（客户端 IP）在窗口内累计失败次数，达阈值则进入冷却期。"""

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 300.0,
        cooldown_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max(1, max_failures)
        self._window = window_seconds
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._buckets: dict[str, _Bucket] = {}

    def _prune(self, bucket: _Bucket, now: float) -> None:
        cutoff = now - self._window
        bucket.failures = [t for t in bucket.failures if t > cutoff]

    def _prune_expired(self, now: float) -> None:
        """定期清理过期且未锁定的 IP 桶，防止内存无界增长。"""
        if len(self._buckets) < 256:
            return
        expired = [
            k
            for k, b in self._buckets.items()
            if b.locked_until <= now and (not b.failures or max(b.failures) <= now - self._window)
        ]
        for k in expired:
            self._buckets.pop(k, None)

    def check(self, key: str) -> None:
        """冷却期内抛 RATE_LIMITED（429）；否则清理过期计数。登录前调用。"""
        now = self._clock()
        self._prune_expired(now)
        bucket = self._buckets.get(key)
        if bucket is None:
            return
        if bucket.locked_until > now:
            retry_ms = int((bucket.locked_until - now) * 1000)
            raise rate_limited(retry_ms)
        self._prune(bucket, now)
        if not bucket.failures:
            self._buckets.pop(key, None)

    def record_failure(self, key: str) -> None:
        """记一次失败；窗口内达阈值则锁定并清空计数。"""
        now = self._clock()
        bucket = self._buckets.setdefault(key, _Bucket())
        self._prune(bucket, now)
        bucket.failures.append(now)
        if len(bucket.failures) >= self._max:
            bucket.locked_until = now + self._cooldown
            bucket.failures.clear()

    def reset(self, key: str) -> None:
        """登录成功后清除该 key 的失败计数与锁定。"""
        self._buckets.pop(key, None)
