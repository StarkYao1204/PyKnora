"""Login limits share failure counts and cooldowns through the database."""

import pytest
from sqlalchemy import select

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.accounts.models import LoginRateBucket
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.service import IdentityService


async def _denied(service, ip, code, *, username="alice"):
    with pytest.raises(DomainError) as result:
        await service.login(username, "wrong", ip)
    assert result.value.code == code
    return result.value


async def test_limits_survive_service_restart(session_factory, create_user) -> None:
    await create_user()
    now = [0.0]

    def make_service():
        return IdentityService(
            session_factory,
            rate_limiter=LoginRateLimiter(
                max_failures=3, window_seconds=60, cooldown_seconds=30, clock=lambda: now[0]
            ),
        )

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
    service = IdentityService(
        session_factory,
        rate_limiter=LoginRateLimiter(
            max_failures=3, window_seconds=10, cooldown_seconds=5, clock=lambda: now[0]
        ),
    )
    await _denied(service, "old-client", "INVALID_CREDENTIALS")
    await _denied(service, "active-client", "INVALID_CREDENTIALS")
    now[0] += 6
    await _denied(service, "active-client", "INVALID_CREDENTIALS")
    now[0] += 6
    await _denied(service, "active-client", "INVALID_CREDENTIALS")
    async with session_factory() as session:
        bucket = (await session.scalars(select(LoginRateBucket))).one()
        assert bucket.failures == [6.0, 12.0]
    await _denied(service, "active-client", "INVALID_CREDENTIALS")
    await _denied(service, "active-client", "RATE_LIMITED")


async def test_success_resets_only_the_current_client(session_factory, create_user) -> None:
    await create_user()
    service = IdentityService(session_factory, rate_limiter=LoginRateLimiter(max_failures=2))
    await _denied(service, "other", "INVALID_CREDENTIALS", username="missing-user")
    await _denied(service, "other", "INVALID_CREDENTIALS", username="missing-user")
    await _denied(service, "current", "INVALID_CREDENTIALS")
    await service.login("alice", "secret", "current")
    await _denied(service, "current", "INVALID_CREDENTIALS")
    await _denied(service, "other", "RATE_LIMITED")
    assert (await service.login("alice", "secret", "current")).user.username == "alice"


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
