"""Login limits share failure counts and cooldowns through the database.

Two dimensions are limited at once: the client address and the account. Either one being
in cooldown blocks the attempt; a successful login clears both.
"""

import hashlib

import pytest
from sqlalchemy import select

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.accounts.models import LoginRateBucket
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.service import IdentityService


def _key(name: str) -> str:
    """限流桶的主键是键名的 SHA-256；键名格式见 IdentityService._bucket_keys。"""
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


async def _denied(service, ip, code, *, username="alice"):
    with pytest.raises(DomainError) as result:
        await service.login(username, "wrong", ip)
    assert result.value.code == code
    return result.value


def _service(session_factory, *, max_failures=3, window=60, cooldown=30, clock=None):
    return IdentityService(
        session_factory,
        rate_limiter=LoginRateLimiter(
            max_failures=max_failures,
            window_seconds=window,
            cooldown_seconds=cooldown,
            clock=clock or (lambda: 0.0),
        ),
    )


async def test_limits_survive_service_restart(session_factory, create_user) -> None:
    await create_user()
    now = [0.0]

    def make_service():
        return _service(session_factory, clock=lambda: now[0])

    first = make_service()
    await _denied(first, "ip", "INVALID_CREDENTIALS")
    await _denied(first, "ip", "INVALID_CREDENTIALS")
    await _denied(make_service(), "ip", "INVALID_CREDENTIALS")
    blocked = await _denied(make_service(), "ip", "RATE_LIMITED")
    assert blocked.details == {"retry_after_ms": 30_000}
    with pytest.raises(DomainError) as valid_password:
        await make_service().login("alice", "secret", "ip")
    assert valid_password.value.code == "RATE_LIMITED"

    now[0] += 30
    assert (await make_service().login("alice", "secret", "ip")).user.username == "alice"


async def test_failure_window_slides_and_prunes_expired_clients(session_factory) -> None:
    now = [0.0]
    service = _service(session_factory, window=10, cooldown=5, clock=lambda: now[0])
    await _denied(service, "old-client", "INVALID_CREDENTIALS", username="old-user")
    await _denied(service, "active-client", "INVALID_CREDENTIALS", username="active-user")
    now[0] += 6
    await _denied(service, "active-client", "INVALID_CREDENTIALS", username="active-user")
    now[0] += 6
    await _denied(service, "active-client", "INVALID_CREDENTIALS", username="active-user")
    async with session_factory() as session:
        buckets = {
            bucket.client_key: bucket
            for bucket in (await session.scalars(select(LoginRateBucket))).all()
        }
        # 旧客户端的桶早已过期，被顺带清理；活跃客户端的地址桶只保留窗口内的失败。
        assert _key("ip:old-client") not in buckets
        assert buckets[_key("ip:active-client")].failures == [6.0, 12.0]
        # 账号桶同样在滑动。
        assert buckets[_key("user:active-user")].failures == [6.0, 12.0]
    await _denied(service, "active-client", "INVALID_CREDENTIALS", username="active-user")
    await _denied(service, "active-client", "RATE_LIMITED", username="active-user")


async def test_success_resets_only_the_current_client(session_factory, create_user) -> None:
    await create_user()
    service = _service(session_factory, max_failures=2)
    await _denied(service, "other", "INVALID_CREDENTIALS", username="missing-user")
    await _denied(service, "other", "INVALID_CREDENTIALS", username="missing-user")
    await _denied(service, "current", "INVALID_CREDENTIALS")
    await service.login("alice", "secret", "current")
    await _denied(service, "current", "INVALID_CREDENTIALS")
    await _denied(service, "other", "RATE_LIMITED")
    assert (await service.login("alice", "secret", "current")).user.username == "alice"


async def test_success_clears_both_buckets(session_factory, create_user) -> None:
    """成功登录同时清掉地址桶与账号桶；两个桶都不会残留。"""
    await create_user()
    service = _service(session_factory)
    await _denied(service, "ip", "INVALID_CREDENTIALS")
    await service.login("alice", "secret", "ip")
    async with session_factory() as session:
        buckets = (await session.scalars(select(LoginRateBucket))).all()
    assert buckets == []


async def test_account_is_locked_across_addresses(session_factory, create_user) -> None:
    """按账号限流：换来源地址继续试同一个账号，同样被拦——分布式撞库不再绕过限流。"""
    await create_user()
    service = _service(session_factory, max_failures=5, window=300, cooldown=300)
    for attempt in range(5):
        await _denied(service, f"10.0.0.{attempt + 1}", "INVALID_CREDENTIALS")
    # 口令正确也不行：账号本身在冷却中。
    with pytest.raises(DomainError) as blocked:
        await service.login("alice", "secret", "10.9.9.9")
    assert blocked.value.code == "RATE_LIMITED"
    # 账号桶不影响同一来源地址上的其他账号。
    await create_user("bob")
    assert (await service.login("bob", "secret", "10.0.0.1")).user.username == "bob"


async def test_address_is_locked_across_accounts(session_factory, create_user) -> None:
    """按来源地址限流：同一地址换着账号试，同样被拦。"""
    await create_user()
    await create_user("bob")
    service = _service(session_factory, max_failures=5, window=300, cooldown=300)
    for attempt in range(5):
        await _denied(service, "10.0.0.7", "INVALID_CREDENTIALS", username=f"nobody-{attempt}")
    with pytest.raises(DomainError) as blocked:
        await service.login("bob", "secret", "10.0.0.7")
    assert blocked.value.code == "RATE_LIMITED"
    # 地址桶不影响其他来源地址上的账号。
    assert (await service.login("alice", "secret", "10.0.0.8")).user.username == "alice"


async def test_login_http_limits_by_server_client_address(client) -> None:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
    for attempt in range(6):
        result = await client.post(
            "/api/v1/auth/login",
            json={"username": "missing-user", "password": "wrong"},
            headers={"X-CSRF-Token": csrf, "X-Forwarded-For": f"192.0.2.{attempt + 1}"},
        )
        assert result.status_code == (429 if attempt == 5 else 401)
    assert result.json()["error"]["details"]["retry_after_ms"] > 0


async def test_expired_buckets_do_not_break_the_next_failure(session_factory, create_user) -> None:
    """两个桶同时过期后再失败一次：仍是 401，而不是对已删除的行发 UPDATE 抛 StaleDataError（500）。

    同一次登录先登记地址桶，再登记账号桶。清理过期桶时若把同一事务里已加载的账号桶一并删掉，
    随后登记账号桶就会匹配不到行。
    """
    await create_user()
    now = [0.0]
    service = _service(
        session_factory, max_failures=5, window=300, cooldown=300, clock=lambda: now[0]
    )
    await _denied(service, "ip", "INVALID_CREDENTIALS")
    await _denied(service, "ip", "INVALID_CREDENTIALS")
    now[0] += 301  # 地址桶与账号桶同时过了窗口
    await _denied(service, "ip", "INVALID_CREDENTIALS")
    assert (await service.login("alice", "secret", "ip")).user.username == "alice"
