"""AuthzPort 实现：身份解析、库级授权与跨租户隔离。"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from pyknora.contracts.enums import ActorType, GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal
from pyknora.modules.identity.accounts.models import AuthSession, User
from pyknora.modules.identity.accounts.repository import utc_now
from pyknora.modules.identity.tenancy.models import KbAccess, Workspace, WorkspaceMember


async def _seed(
    session_factory, *, role: str, level: str | None = None, can_create_kb: bool = False
):
    user_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            User(
                user_id=user_id,
                username=f"u{user_id.hex[:8]}",
                display_name="U",
                password_hash="x",
            )
        )
        session.add(Workspace(workspace_id=ws_id, name="ws"))
        session.add(
            WorkspaceMember(
                workspace_id=ws_id, user_id=user_id, role=role, can_create_kb=can_create_kb
            )
        )
        if level is not None:
            session.add(KbAccess(workspace_id=ws_id, kb_id=kb_id, user_id=user_id, level=level))
        await session.commit()
    return user_id, ws_id, kb_id


async def _add_session(session_factory, user_id: uuid.UUID) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=session_id,
                user_id=user_id,
                token_hash="a" * 64,
                expires_at=utc_now() + timedelta(hours=1),
            )
        )
        await session.commit()
    return session_id


def _ctx(user_id: uuid.UUID, ws_id: uuid.UUID, role: Role) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=user_id,
        workspace_id=ws_id,
        role=role,
        auth_session_id=None,
    )


async def test_resolve_returns_role(session_factory, authz) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="CONTRIBUTOR")
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    ctx = await authz.resolve(principal, ws_id, uuid.uuid4())
    assert ctx.role == Role.CONTRIBUTOR
    assert ctx.workspace_id == ws_id


async def test_resolve_invalid_session_forbidden(session_factory, authz) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="CONTRIBUTOR")
    principal = AuthPrincipal(user_id=user_id, auth_session_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, ws_id, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


async def test_resolve_non_member_forbidden(session_factory, authz) -> None:
    user_id, _, _ = await _seed(session_factory, role="CONTRIBUTOR")
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    # 有有效会话，但访问非成员租户 → 403 且不泄露资源存在性
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, uuid.uuid4(), uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


async def test_admin_require_kbs_any_kb(session_factory, authz) -> None:
    user_id, ws_id, kb_id = await _seed(session_factory, role="WORKSPACE_ADMIN")
    scope = await authz.require_kbs(
        _ctx(user_id, ws_id, Role.WORKSPACE_ADMIN), [kb_id], GrantLevel.MANAGE
    )
    assert scope.kb_ids == [kb_id]


async def test_contributor_require_kbs_by_grant(session_factory, authz) -> None:
    user_id, ws_id, kb_id = await _seed(session_factory, role="CONTRIBUTOR", level="WRITE")
    ctx = _ctx(user_id, ws_id, Role.CONTRIBUTOR)
    scope = await authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)
    assert scope.kb_ids == [kb_id]
    with pytest.raises(DomainError):
        await authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)


async def test_contributor_without_grant_forbidden(session_factory, authz) -> None:
    user_id, ws_id, kb_id = await _seed(session_factory, role="CONTRIBUTOR")
    with pytest.raises(DomainError):
        await authz.require_kbs(_ctx(user_id, ws_id, Role.CONTRIBUTOR), [kb_id], GrantLevel.READ)


async def test_use_capped_to_read(session_factory, authz) -> None:
    user_id, ws_id, kb_id = await _seed(session_factory, role="KNOWLEDGE_USER", level="WRITE")
    ctx = _ctx(user_id, ws_id, Role.KNOWLEDGE_USER)
    await authz.require_kbs(ctx, [kb_id], GrantLevel.READ)
    with pytest.raises(DomainError):
        await authz.require_kbs(ctx, [kb_id], GrantLevel.WRITE)


async def test_admin_can_create_knowledge_base(session_factory, authz) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="WORKSPACE_ADMIN")
    await authz.require_can_create_knowledge_base(_ctx(user_id, ws_id, Role.WORKSPACE_ADMIN))


async def test_contributor_with_flag_can_create_knowledge_base(session_factory, authz) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="CONTRIBUTOR", can_create_kb=True)
    await authz.require_can_create_knowledge_base(_ctx(user_id, ws_id, Role.CONTRIBUTOR))


async def test_contributor_without_flag_cannot_create_knowledge_base(
    session_factory, authz
) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="CONTRIBUTOR", can_create_kb=False)
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(_ctx(user_id, ws_id, Role.CONTRIBUTOR))
    assert exc.value.code == "FORBIDDEN"


async def test_user_cannot_create_knowledge_base(session_factory, authz) -> None:
    user_id, ws_id, _ = await _seed(session_factory, role="KNOWLEDGE_USER", can_create_kb=True)
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(_ctx(user_id, ws_id, Role.KNOWLEDGE_USER))
    assert exc.value.code == "FORBIDDEN"


async def test_non_member_cannot_create_knowledge_base(session_factory, authz) -> None:
    user_id, _, _ = await _seed(session_factory, role="WORKSPACE_ADMIN")
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(
            _ctx(user_id, uuid.uuid4(), Role.WORKSPACE_ADMIN)
        )
    assert exc.value.code == "FORBIDDEN"
