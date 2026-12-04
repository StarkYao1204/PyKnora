"""AuthzPort 实现：身份解析、两角色库级权限、库存在性校验与跨租户隔离。"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from pyknora.contracts.enums import ActorType, GrantLevel, Role, UserStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal
from pyknora.modules.identity.accounts.models import AuthSession, User
from pyknora.modules.identity.accounts.repository import utc_now
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember


class _StubKbScope:
    """KnowledgeScopePort 的测试替身：一张「库 → 工作区/归属人」表，不在表里的库视为不存在。"""

    def __init__(
        self,
        existing: dict[uuid.UUID, uuid.UUID] | None = None,
        owners: dict[uuid.UUID, uuid.UUID] | None = None,
    ) -> None:
        self.existing = existing or {}
        self.owners = owners or {}

    async def find_kb_access(self, kb_ids, tx=None):
        from pyknora.contracts.identity import KbAccess

        return {
            kb_id: KbAccess(
                kb_id=kb_id,
                workspace_id=self.existing[kb_id],
                owner_user_id=self.owners.get(kb_id),
            )
            for kb_id in kb_ids
            if kb_id in self.existing
        }

    async def find_active_kbs(self, workspace_id, kb_ids, tx=None):
        return [kb_id for kb_id in kb_ids if self.existing.get(kb_id) == workspace_id]

    async def find_kb_workspaces(self, kb_ids, tx=None):
        return {kb_id: self.existing[kb_id] for kb_id in kb_ids if kb_id in self.existing}


async def _seed(
    session_factory,
    *,
    role: str,
    status: str = "ACTIVE",
    enabled: bool = True,
) -> tuple[uuid.UUID, uuid.UUID]:
    user_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            User(
                user_id=user_id,
                username=f"u{user_id.hex[:8]}",
                display_name="U",
                password_hash="x",
                status=status,
            )
        )
        session.add(Workspace(workspace_id=ws_id, name="ws"))
        session.add(
            WorkspaceMember(workspace_id=ws_id, user_id=user_id, role=role, enabled=enabled)
        )
        await session.commit()
    return user_id, ws_id


async def _add_session(
    session_factory, user_id: uuid.UUID, token_hash: str = "a" * 64
) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=session_id,
                user_id=user_id,
                token_hash=token_hash,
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


def _raises(exc_info, code: str, status: int | None = None) -> None:
    assert exc_info.value.code == code
    if status is not None:
        assert exc_info.value.status == status


# ── resolve：身份解析 ──────────────────────────────────────────────────────


async def test_resolve_returns_role_from_membership(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    ctx = await authz.resolve(principal, ws_id, uuid.uuid4())
    assert ctx.role == Role.USER
    assert ctx.workspace_id == ws_id
    assert ctx.actor_id == user_id


async def test_resolve_invalid_session_forbidden(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    principal = AuthPrincipal(user_id=user_id, auth_session_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, ws_id, uuid.uuid4())
    _raises(exc, "FORBIDDEN")


async def test_resolve_non_member_forbidden(session_factory, authz) -> None:
    user_id, _ = await _seed(session_factory, role="USER")
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    # 有有效会话，但访问非成员租户 → 403 且不泄露资源存在性
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, uuid.uuid4(), uuid.uuid4())
    _raises(exc, "FORBIDDEN")


@pytest.mark.parametrize("status", [UserStatus.PENDING.value, UserStatus.REJECTED.value])
async def test_resolve_rejects_accounts_that_are_not_active(
    session_factory, authz, status: str
) -> None:
    """待审核 / 被拒绝的账号即使有会话、有成员关系也不能进入工作区。"""
    user_id, ws_id = await _seed(session_factory, role="USER", status=status)
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, ws_id, uuid.uuid4())
    _raises(exc, "FORBIDDEN")


async def test_resolve_rejects_disabled_member(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="WORKSPACE_ADMIN", enabled=False)
    session_id = await _add_session(session_factory, user_id)
    principal = AuthPrincipal(user_id=user_id, auth_session_id=session_id)
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, ws_id, uuid.uuid4())
    _raises(exc, "FORBIDDEN")


# ── require_kbs：两角色的库级权限 ────────────────────────────────────────


async def test_admin_holds_manage_on_any_knowledge_base(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="WORKSPACE_ADMIN")
    kb_id = uuid.uuid4()
    for action in (GrantLevel.READ, GrantLevel.WRITE, GrantLevel.MANAGE):
        scope = await authz.require_kbs(_ctx(user_id, ws_id, Role.WORKSPACE_ADMIN), [kb_id], action)
        assert scope.kb_ids == [kb_id]
        assert scope.action == action


async def test_user_holds_read_and_write_but_not_manage(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    kb_id = uuid.uuid4()
    ctx = _ctx(user_id, ws_id, Role.USER)
    for action in (GrantLevel.READ, GrantLevel.WRITE):
        assert (await authz.require_kbs(ctx, [kb_id], action)).kb_ids == [kb_id]
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(ctx, [kb_id], GrantLevel.MANAGE)
    _raises(exc, "FORBIDDEN", 403)


async def test_missing_knowledge_base_reads_as_not_found(session_factory) -> None:
    """库不存在或已删除：与「同租户资源缺失」一致按 404，而不是放行或 403。"""
    kb_id = uuid.uuid4()
    scoped = AuthzAdapter(session_factory, kb_scope=_StubKbScope({uuid.uuid4(): uuid.uuid4()}))
    unscoped = AuthzAdapter(session_factory)
    user_id, ws_id = await _seed(session_factory, role="USER")
    ctx = _ctx(user_id, ws_id, Role.USER)

    with pytest.raises(DomainError) as exc:
        await scoped.require_kbs(ctx, [kb_id], GrantLevel.READ)
    _raises(exc, "NOT_FOUND", 404)
    # 未注入库存在性端口时不做这项校验（兼容只装配 identity 的场景）。
    assert (await unscoped.require_kbs(ctx, [kb_id], GrantLevel.READ)).kb_ids == [kb_id]


async def test_knowledge_base_of_another_workspace_is_forbidden(session_factory) -> None:
    """别的工作区的库 → 403（跨工作区）；与「库不存在 → 404」区分开。"""
    kb_id, foreign_ws = uuid.uuid4(), uuid.uuid4()
    scoped = AuthzAdapter(session_factory, kb_scope=_StubKbScope({kb_id: foreign_ws}))
    user_id, ws_id = await _seed(session_factory, role="WORKSPACE_ADMIN")
    for action in (GrantLevel.READ, GrantLevel.WRITE, GrantLevel.MANAGE):
        with pytest.raises(DomainError) as exc:
            await scoped.require_kbs(_ctx(user_id, ws_id, Role.WORKSPACE_ADMIN), [kb_id], action)
        _raises(exc, "FORBIDDEN", 403)
    # 后台复验走同一条规则。
    with pytest.raises(DomainError) as exc_recheck:
        await scoped.recheck_actor(ws_id, user_id, [kb_id], GrantLevel.READ)
    _raises(exc_recheck, "FORBIDDEN", 403)


async def test_batch_with_a_foreign_knowledge_base_is_forbidden(session_factory) -> None:
    """一批里混进别的工作区的库：整批 403，不返回「部分放行」的范围。"""
    own, foreign = uuid.uuid4(), uuid.uuid4()
    user_id, ws_id = await _seed(session_factory, role="WORKSPACE_ADMIN")
    scoped = AuthzAdapter(
        session_factory, kb_scope=_StubKbScope({own: ws_id, foreign: uuid.uuid4()})
    )
    ctx = _ctx(user_id, ws_id, Role.WORKSPACE_ADMIN)
    assert (await scoped.require_kbs(ctx, [own], GrantLevel.READ)).kb_ids == [own]
    with pytest.raises(DomainError) as exc:
        await scoped.require_kbs(ctx, [own, foreign], GrantLevel.READ)
    _raises(exc, "FORBIDDEN", 403)
    # 本工作区的库 + 不存在的库：按不存在处理（404）。
    with pytest.raises(DomainError) as exc_missing:
        await scoped.require_kbs(ctx, [own, uuid.uuid4()], GrantLevel.READ)
    _raises(exc_missing, "NOT_FOUND", 404)


async def test_existing_knowledge_base_passes(session_factory) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    kb_id = uuid.uuid4()
    scoped = AuthzAdapter(
        session_factory,
        kb_scope=_StubKbScope({kb_id: ws_id}, owners={kb_id: user_id}),
    )
    assert (
        await scoped.require_kbs(_ctx(user_id, ws_id, Role.USER), [kb_id], GrantLevel.READ)
    ).kb_ids == [kb_id]


async def test_non_member_require_kbs_forbidden(session_factory, authz) -> None:
    user_id, _ = await _seed(session_factory, role="WORKSPACE_ADMIN")
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(
            _ctx(user_id, uuid.uuid4(), Role.WORKSPACE_ADMIN), [uuid.uuid4()], GrantLevel.READ
        )
    _raises(exc, "FORBIDDEN")


async def test_role_in_context_is_not_trusted(session_factory, authz) -> None:
    """零信任：请求上下文自称管理员，但库里的成员记录是普通用户 → 按普通用户判定。"""
    user_id, ws_id = await _seed(session_factory, role="USER")
    forged = _ctx(user_id, ws_id, Role.WORKSPACE_ADMIN)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(forged, [uuid.uuid4()], GrantLevel.MANAGE)
    _raises(exc, "FORBIDDEN")
    # 返回的范围以库里的角色为准。
    scope = await authz.require_kbs(forged, [uuid.uuid4()], GrantLevel.READ)
    assert scope.context.role == Role.USER


async def test_disabled_member_loses_access_immediately(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    ctx = _ctx(user_id, ws_id, Role.USER)
    assert (await authz.require_kbs(ctx, [uuid.uuid4()], GrantLevel.READ)).kb_ids
    async with session_factory() as session:
        member = await session.get(WorkspaceMember, (ws_id, user_id))
        member.enabled = False
        await session.commit()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(ctx, [uuid.uuid4()], GrantLevel.READ)
    _raises(exc, "FORBIDDEN")


# ── recheck_actor：Worker 侧不带会话的复核 ────────────────────────────────


async def test_recheck_actor_uses_the_same_rules(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER")
    scope = await authz.recheck_actor(ws_id, user_id, [uuid.uuid4()], GrantLevel.WRITE)
    assert scope.context.role == Role.USER
    assert scope.context.auth_session_id is None
    with pytest.raises(DomainError):
        await authz.recheck_actor(ws_id, user_id, [uuid.uuid4()], GrantLevel.MANAGE)


async def test_recheck_actor_rejects_disabled_member(session_factory, authz) -> None:
    user_id, ws_id = await _seed(session_factory, role="USER", enabled=False)
    with pytest.raises(DomainError) as exc:
        await authz.recheck_actor(ws_id, user_id, [uuid.uuid4()], GrantLevel.READ)
    _raises(exc, "FORBIDDEN")


# ── 建库 ──────────────────────────────────────────────────────────────────


async def test_only_admin_can_create_knowledge_base(session_factory, authz) -> None:
    admin_id, ws_id = await _seed(session_factory, role="WORKSPACE_ADMIN")
    await authz.require_can_create_knowledge_base(_ctx(admin_id, ws_id, Role.WORKSPACE_ADMIN))
    # 同一工作区里的普通用户不能建库，哪怕上下文里自称管理员。
    user_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            User(
                user_id=user_id, username=f"u{user_id.hex[:8]}", display_name="U", password_hash="x"
            )
        )
        session.add(WorkspaceMember(workspace_id=ws_id, user_id=user_id, role="USER"))
        await session.commit()
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(_ctx(user_id, ws_id, Role.WORKSPACE_ADMIN))
    _raises(exc, "FORBIDDEN")


async def test_non_member_cannot_create_knowledge_base(session_factory, authz) -> None:
    user_id, _ = await _seed(session_factory, role="WORKSPACE_ADMIN")
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(
            _ctx(user_id, uuid.uuid4(), Role.WORKSPACE_ADMIN)
        )
    _raises(exc, "FORBIDDEN")


# ── 会话令牌摘要 ──────────────────────────────────────────────────────────


async def test_session_token_hash_must_be_unique(session_factory) -> None:
    """每个已登录请求都按 token_hash 查会话：摘要必须唯一且有索引。"""
    user_id, _ = await _seed(session_factory, role="USER")
    await _add_session(session_factory, user_id, token_hash="b" * 64)
    with pytest.raises(IntegrityError):
        await _add_session(session_factory, user_id, token_hash="b" * 64)
