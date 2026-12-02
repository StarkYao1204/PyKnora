"""会话过期、注销拒绝、CSRF 拒绝与完整登录流程。"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.accounts.models import AuthSession
from pyknora.modules.identity.accounts.repository import hash_session_token, utc_now


async def test_expired_session_rejected(session_factory, identity, create_user) -> None:
    user_id = await create_user()
    token = "expired-token"
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=uuid.uuid4(),
                user_id=user_id,
                token_hash=hash_session_token(token),
                expires_at=utc_now() - timedelta(seconds=1),
            )
        )
        await session.commit()
    assert await identity.resolve_session(token) is None


async def test_revoked_session_rejected(session_factory, identity, create_user) -> None:
    user_id = await create_user()
    token = "revoked-token"
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=uuid.uuid4(),
                user_id=user_id,
                token_hash=hash_session_token(token),
                expires_at=utc_now() + timedelta(hours=1),
                revoked_at=utc_now(),
            )
        )
        await session.commit()
    assert await identity.resolve_session(token) is None


async def test_get_user_requires_session(identity) -> None:
    with pytest.raises(DomainError) as exc:
        await identity.get_user(None)
    assert exc.value.code == "SESSION_REQUIRED"


# ── HTTP 集成：CSRF 与完整登录流程 ──


async def test_login_without_csrf_rejected(client, create_user) -> None:
    await create_user()
    resp = await client.post("/api/v1/auth/login", json={"username": "alice", "password": "secret"})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "CSRF_INVALID"


async def test_login_wrong_csrf_rejected(client, create_user) -> None:
    await create_user()
    csrf_resp = await client.get("/api/v1/auth/csrf")
    csrf_resp.json()  # 仅分配 Cookie
    resp = await client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "secret"},
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "CSRF_INVALID"


async def test_csrf_login_me_logout_flow(client, create_user) -> None:
    await create_user()
    # 1. 取 CSRF（分配 CSRF Cookie）
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["data"]["csrf_token"]

    # 2. 登录（带 CSRF）→ 下发会话 Cookie 并轮换 CSRF
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "secret"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert login_resp.status_code == 200
    data = login_resp.json()["data"]
    assert data["user"]["username"] == "alice"
    assert data["csrf_token"] != csrf_token  # 登录后轮换

    # 3. me：会话 Cookie 生效
    me_resp = await client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["username"] == "alice"

    # 4. logout（带轮换后的 CSRF）
    logout_resp = await client.post(
        "/api/v1/auth/logout", headers={"X-CSRF-Token": data["csrf_token"]}
    )
    assert logout_resp.status_code == 200

    # 5. 登出后 me 应 401
    me2 = await client.get("/api/v1/auth/me")
    assert me2.status_code == 401
