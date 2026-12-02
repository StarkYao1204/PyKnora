"""S-A6 跨租户与角色权限矩阵专项回归（403 用例集）。

对照架构 §9.1 权限矩阵中 A 负责的行，集中验证：
- 登录/切换工作区：仅已授权成员可 resolve，非成员与无效会话 403；
- 库授权矩阵：ADM 恒 MANAGE、CON 按授权、USE 上限 READ；
- 跨租户隔离：同人跨租户角色不同、跨租户 kb 403、跨租户运行不泄露存在性；
- 撤权即时生效：授权后可用，撤权后立即 403；
- 运行/审计隔离：ADM 本租户、CON 仅本人、USE 禁止。

本套件可独立运行：uv run pytest src/pyknora/platform/tests/test_cross_slice_permissions.py
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from pyknora.contracts.auth import AuthContext, AuthPrincipal, KbGrantInput
from pyknora.contracts.enums import ActorType, AuditOutcome, GrantLevel, Role, RunKind
from pyknora.contracts.errors import DomainError
from pyknora.contracts.runtime import AuditEventInput, RunStartSpec
from pyknora.platform.identity.models import AuthSession
from pyknora.platform.identity.repository import utc_now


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


# ── 一、登录 / 切换工作区（§9.1 第 1 行）─────────────────────────────


async def test_same_user_gets_different_role_per_tenant(
    session_factory, authz, seed
) -> None:
    """同一用户跨租户角色不同：admin 在 ws1 是 ADM、在 ws2 是 USE。"""
    s = await seed()
    session_id = await _add_session(session_factory, s.admin)
    principal = AuthPrincipal(user_id=s.admin, auth_session_id=session_id)

    ctx_ws1 = await authz.resolve(principal, s.ws1, uuid.uuid4())
    assert ctx_ws1.role == Role.WORKSPACE_ADMIN

    ctx_ws2 = await authz.resolve(principal, s.ws2, uuid.uuid4())
    assert ctx_ws2.role == Role.KNOWLEDGE_USER


async def test_resolve_non_member_forbidden(session_factory, authz, seed) -> None:
    """非成员访问租户 → 403，不泄露资源存在性。"""
    s = await seed()
    session_id = await _add_session(session_factory, s.outsider)
    principal = AuthPrincipal(user_id=s.outsider, auth_session_id=session_id)
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws1, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


async def test_resolve_invalid_session_forbidden(session_factory, authz, seed) -> None:
    """成员但会话无效 → 403。"""
    s = await seed()
    principal = AuthPrincipal(user_id=s.admin, auth_session_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws1, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


# ── 二、库授权矩阵 + 跨租户（§9.1 第 3–5 行 + 撤权）─────────────────────


async def test_admin_manage_without_grant(authz, seed) -> None:
    """ADM 恒 MANAGE，无需库授权即可通过最高级校验。"""
    s = await seed()
    scope = await authz.require_kbs(
        _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN), [s.kb1], GrantLevel.MANAGE
    )
    assert scope.kb_ids == [s.kb1]


async def test_contributor_grant_matrix(authz, tenancy, seed) -> None:
    """CON 按库授权：WRITE 授权下 READ/WRITE 通过、MANAGE 拒绝；无授权拒绝。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(
        admin_ctx, s.kb1, s.contributor, KbGrantInput(level=GrantLevel.WRITE)
    )

    con_ctx = _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR)
    await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.READ)
    await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.WRITE)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.MANAGE)
    assert exc.value.code == "FORBIDDEN"

    # user（USE）无授权 → 拒绝
    with pytest.raises(DomainError):
        await authz.require_kbs(
            _ctx(s.user, s.ws1, Role.KNOWLEDGE_USER), [s.kb1], GrantLevel.READ
        )


async def test_user_capped_to_read(authz, tenancy, seed) -> None:
    """USE 上限 READ：即便被授 WRITE，也只按 READ 封顶。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(
        admin_ctx, s.kb1, s.user, KbGrantInput(level=GrantLevel.WRITE)
    )

    use_ctx = _ctx(s.user, s.ws1, Role.KNOWLEDGE_USER)
    await authz.require_kbs(use_ctx, [s.kb1], GrantLevel.READ)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(use_ctx, [s.kb1], GrantLevel.WRITE)
    assert exc.value.code == "FORBIDDEN"


async def test_cross_tenant_kb_isolation(authz, seed) -> None:
    """同人在 A 租户可访问 kb，在 B 租户对同一 kb → 403（跨租户隔离）。"""
    s = await seed()
    # admin 在 ws1（ADM）可访问 kb1
    await authz.require_kbs(
        _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN), [s.kb1], GrantLevel.READ
    )
    # admin 在 ws2 仅为 USE 且无 kb1 授权 → 403
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(
            _ctx(s.admin, s.ws2, Role.KNOWLEDGE_USER), [s.kb1], GrantLevel.READ
        )
    assert exc.value.code == "FORBIDDEN"


async def test_recheck_actor_non_member_forbidden(authz, seed) -> None:
    """recheck_actor（后台复验）对非成员 → 403。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.recheck_actor(s.ws1, s.outsider, [s.kb1], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


async def test_revoke_takes_effect_immediately(authz, tenancy, seed) -> None:
    """撤权即时生效：授权后可用，撤权后立即 403。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(
        admin_ctx, s.kb1, s.contributor, KbGrantInput(level=GrantLevel.READ)
    )

    con_ctx = _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR)
    await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.READ)

    await tenancy.delete_grant(admin_ctx, s.kb1, s.contributor)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


# ── 三、运行 / 审计隔离（§9.1 最后一行）─────────────────────────────


async def test_get_run_admin_sees_any(run_port, runtime, seed) -> None:
    """ADM 可查本租户任意运行。"""
    s = await seed()
    run = await run_port.start(
        RunStartSpec(
            context=_ctx(s.contributor, s.ws1, Role.CONTRIBUTOR), kind=RunKind.INGEST
        )
    )
    view = await runtime.get_run(_ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN), run.run_id)
    assert view.run_id == run.run_id


async def test_get_run_contributor_only_own(run_port, runtime, seed) -> None:
    """CON 仅能查本人发起的运行，查他人 → 403。"""
    s = await seed()
    own = await run_port.start(
        RunStartSpec(
            context=_ctx(s.contributor, s.ws1, Role.CONTRIBUTOR), kind=RunKind.INGEST
        )
    )
    other = await run_port.start(
        RunStartSpec(
            context=_ctx(s.user, s.ws1, Role.KNOWLEDGE_USER), kind=RunKind.INGEST
        )
    )

    await runtime.get_run(_ctx(s.contributor, s.ws1, Role.CONTRIBUTOR), own.run_id)
    with pytest.raises(DomainError) as exc:
        await runtime.get_run(
            _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR), other.run_id
        )
    assert exc.value.code == "FORBIDDEN"


async def test_get_run_cross_tenant_not_found(run_port, runtime, seed) -> None:
    """跨租户查运行 → 404，不泄露存在性。"""
    s = await seed()
    run = await run_port.start(
        RunStartSpec(
            context=_ctx(s.contributor, s.ws1, Role.CONTRIBUTOR), kind=RunKind.INGEST
        )
    )
    with pytest.raises(DomainError) as exc:
        await runtime.get_run(_ctx(s.admin, s.ws2, Role.KNOWLEDGE_USER), run.run_id)
    assert exc.value.code == "NOT_FOUND"


async def test_list_audit_admin_only(run_port, runtime, seed) -> None:
    """审计日志仅 ADM 可查；CON / USE → 403。"""
    s = await seed()
    await run_port.audit(
        AuditEventInput(
            context=_ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN),
            action="KB_GRANTED",
            outcome=AuditOutcome.SUCCESS,
            target_type="KB_GRANT",
        )
    )

    page = await runtime.list_audit_events(
        _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN),
        limit=20,
        cursor=None,
        run_id=None,
        action=None,
        from_at=None,
        to_at=None,
    )
    assert len(page.items) == 1

    with pytest.raises(DomainError) as exc:
        await runtime.list_audit_events(
            _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR),
            limit=20,
            cursor=None,
            run_id=None,
            action=None,
            from_at=None,
            to_at=None,
        )
    assert exc.value.code == "FORBIDDEN"

    with pytest.raises(DomainError) as exc:
        await runtime.list_audit_events(
            _ctx(s.user, s.ws1, Role.KNOWLEDGE_USER),
            limit=20,
            cursor=None,
            run_id=None,
            action=None,
            from_at=None,
            to_at=None,
        )
    assert exc.value.code == "FORBIDDEN"
