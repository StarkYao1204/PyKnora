"""登录失败限流：LoginRateLimiter 单测 + IdentityService 集成。"""

from __future__ import annotations

import pytest

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.service import IdentityService


def test_limiter_locks_after_max_failures_then_recovers() -> None:
    now = [0.0]
    limiter = LoginRateLimiter(
        max_failures=3, window_seconds=60, cooldown_seconds=30, clock=lambda: now[0]
    )
    for _ in range(3):
        limiter.check("ip")
        limiter.record_failure("ip")
    with pytest.raises(DomainError) as exc:
        limiter.check("ip")
    assert exc.value.code == "RATE_LIMITED"
    assert exc.value.details["retry_after_ms"] > 0

    now[0] += 31  # 冷却期满
    limiter.check("ip")  # 不再抛错


def test_limiter_window_slides() -> None:
    now = [0.0]
    limiter = LoginRateLimiter(
        max_failures=3, window_seconds=10, cooldown_seconds=5, clock=lambda: now[0]
    )
    limiter.record_failure("ip")
    now[0] += 6
    limiter.record_failure("ip")
    now[0] += 6  # 第一次失败已滑出窗口（>10s）
    limiter.record_failure("ip")
    limiter.check("ip")  # 窗口内仅 2 次，未达阈值，不锁


def test_limiter_keys_are_independent() -> None:
    limiter = LoginRateLimiter(max_failures=2, window_seconds=60, cooldown_seconds=30)
    limiter.record_failure("ip1")
    limiter.record_failure("ip1")
    with pytest.raises(DomainError):
        limiter.check("ip1")
    limiter.check("ip2")  # 其他 IP 不受影响


async def test_login_locks_after_repeated_failures(session_factory, create_user) -> None:
    await create_user()
    now = [0.0]
    limiter = LoginRateLimiter(
        max_failures=3, window_seconds=60, cooldown_seconds=30, clock=lambda: now[0]
    )
    svc = IdentityService(session_factory, session_ttl_seconds=3600, rate_limiter=limiter)
    ip = "10.0.0.9"

    for _ in range(3):
        with pytest.raises(DomainError) as exc:
            await svc.login("alice", "wrong", ip)
        assert exc.value.code == "INVALID_CREDENTIALS"

    # 冷却期内即便密码正确也被限流拦截
    with pytest.raises(DomainError) as exc:
        await svc.login("alice", "secret", ip)
    assert exc.value.code == "RATE_LIMITED"

    now[0] += 31
    result = await svc.login("alice", "secret", ip)
    assert result.user.username == "alice"


async def test_login_success_resets_failure_counter(session_factory, create_user) -> None:
    await create_user()
    limiter = LoginRateLimiter(max_failures=3, window_seconds=60, cooldown_seconds=30)
    svc = IdentityService(session_factory, session_ttl_seconds=3600, rate_limiter=limiter)
    ip = "10.0.0.10"

    for _ in range(2):
        with pytest.raises(DomainError):
            await svc.login("alice", "wrong", ip)
    await svc.login("alice", "secret", ip)  # 成功 → 计数清零

    for _ in range(2):  # 重新计 2 次，未达阈值 3
        with pytest.raises(DomainError):
            await svc.login("alice", "wrong", ip)
    result = await svc.login("alice", "secret", ip)
    assert result.user.username == "alice"


async def test_login_rate_limit_is_per_ip(session_factory, create_user) -> None:
    await create_user()
    limiter = LoginRateLimiter(max_failures=2, window_seconds=60, cooldown_seconds=30)
    svc = IdentityService(session_factory, session_ttl_seconds=3600, rate_limiter=limiter)

    for _ in range(2):
        with pytest.raises(DomainError):
            await svc.login("alice", "wrong", "ip1")
    with pytest.raises(DomainError) as exc:
        await svc.login("alice", "secret", "ip1")
    assert exc.value.code == "RATE_LIMITED"

    result = await svc.login("alice", "secret", "ip2")  # 另一 IP 不受影响
    assert result.user.username == "alice"
