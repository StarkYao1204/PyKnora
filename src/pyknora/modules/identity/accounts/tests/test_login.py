"""成功、失败、会话建立。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.tenancy.models import WorkspaceMember


async def test_login_success_establishes_session(identity, create_user) -> None:
    user_id = await create_user()
    result = await identity.login("alice", "secret")
    assert result.session_token
    assert result.user.user_id == user_id
    assert result.user.username == "alice"
    principal = await identity.resolve_session(result.session_token)
    assert principal is not None
    assert principal.user_id == user_id


async def test_login_wrong_password(identity, create_user) -> None:
    await create_user()
    with pytest.raises(DomainError) as exc:
        await identity.login("alice", "wrong")
    assert exc.value.code == "INVALID_CREDENTIALS"


async def test_login_unknown_user(identity) -> None:
    with pytest.raises(DomainError) as exc:
        await identity.login("nobody", "x")
    assert exc.value.code == "INVALID_CREDENTIALS"


async def test_logout_revokes_session(identity, create_user) -> None:
    await create_user()
    result = await identity.login("alice", "secret")
    assert await identity.resolve_session(result.session_token) is not None
    await identity.logout(result.session_token)
    assert await identity.resolve_session(result.session_token) is None


async def test_get_user_returns_view(identity, create_user) -> None:
    user_id = await create_user()
    result = await identity.login("alice", "secret")
    user = await identity.get_user(result.session_token)
    assert user.user_id == user_id
    assert user.username == "alice"


async def test_login_username_case_insensitive(identity, create_user) -> None:
    user_id = await create_user("Alice")
    result = await identity.login("ALICE", "secret")
    assert result.user.user_id == user_id
    assert result.user.username == "alice"


async def test_disabled_member_cannot_login(identity, create_user, session_factory) -> None:
    """停用成员即使口令正确也返回 403 ACCOUNT_DISABLED。"""
    user_id = await create_user()
    async with session_factory() as session:
        member = (
            await session.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user_id))
        ).one()
        member.enabled = False
        await session.commit()

    with pytest.raises(DomainError) as exc:
        await identity.login("alice", "secret")
    assert exc.value.code == "ACCOUNT_DISABLED" and exc.value.status == 403
