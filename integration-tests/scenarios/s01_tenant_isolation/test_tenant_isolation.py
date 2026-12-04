"""工作区隔离与两角色权限矩阵专项回归（403 / 404 用例集）。

对照架构 §9.1 权限矩阵，集中验证：
- 身份解析：一个账号只属一个工作区；非成员、无效会话一律 403；
- 两角色库级权限：管理员 MANAGE，用户 READ + WRITE，MANAGE（含建库）仅管理员；
- 零信任：请求上下文里伪造的角色 / workspace_id 一律无效，角色以库里的成员记录为准；
- 跨工作区隔离：别的工作区的库 403，已删除 / 不存在的库 404；伪造 workspace_id 403；
  一批里混入外部库则整批拒绝；A 的管理员不能停用 B 的用户；
- 停用即时生效：停用后立刻 403，恢复后立刻可用；最后一位管理员不可停用 / 降级；
- 运行 / 审计隔离：管理员看本工作区全部运行，用户只看自己的，审计仅管理员。

本套件可独立运行：uv run pytest integration-tests/scenarios/s01_tenant_isolation -q
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from pyknora.contracts.enums import ActorType, AuditOutcome, GrantLevel, Role, RunKind
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal, RolePatch
from pyknora.contracts.runtime import AuditEventInput, RunStartSpec
from pyknora.modules.identity.accounts.models import AuthSession
from pyknora.modules.identity.accounts.repository import utc_now


async def _add_session(session_factory, user_id: uuid.UUID) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=session_id,
                user_id=user_id,
                # 令牌摘要在全表唯一，每个会话各不相同。
                token_hash=session_id.hex * 2,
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


def _admin_a(seed) -> AuthContext:
    return _ctx(seed.admin_a, seed.ws_a, Role.WORKSPACE_ADMIN)


def _user_a(seed, user_id: uuid.UUID | None = None) -> AuthContext:
    return _ctx(user_id or seed.alice, seed.ws_a, Role.USER)


# ── 一、身份解析：一个账号只属一个工作区 ──────────────────────────────


async def test_one_account_belongs_to_exactly_one_workspace(session_factory, authz, seed) -> None:
    """A 的管理员换成 B 的 workspace_id 去解析即 403：账号不属于那个工作区。"""
    s = await seed()
    session_id = await _add_session(session_factory, s.admin_a)
    principal = AuthPrincipal(user_id=s.admin_a, auth_session_id=session_id)

    ctx_a = await authz.resolve(principal, s.ws_a, uuid.uuid4())
    assert ctx_a.role == Role.WORKSPACE_ADMIN and ctx_a.workspace_id == s.ws_a

    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws_b, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_resolve_non_member_forbidden(authz, seed) -> None:
    """非成员访问工作区 → 403，不泄露资源存在性。"""
    s = await seed()
    principal = AuthPrincipal(user_id=s.outsider, auth_session_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws_a, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_resolve_invalid_session_forbidden(authz, seed) -> None:
    """成员但会话无效 → 403。"""
    s = await seed()
    principal = AuthPrincipal(user_id=s.admin_a, auth_session_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws_a, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


async def test_resolve_session_of_another_user_forbidden(session_factory, authz, seed) -> None:
    """拿着别人的会话解析自己的身份 → 403。"""
    s = await seed()
    session_id = await _add_session(session_factory, s.bob)
    principal = AuthPrincipal(user_id=s.alice, auth_session_id=session_id)
    with pytest.raises(DomainError) as exc:
        await authz.resolve(principal, s.ws_a, uuid.uuid4())
    assert exc.value.code == "FORBIDDEN"


# ── 二、两角色库级权限（§9.1 权限矩阵）─────────────────────────────────


async def test_admin_holds_manage(authz, seed) -> None:
    """管理员在工作区内拥有 MANAGE：READ / WRITE / MANAGE 全部通过，无需库级授权。"""
    s = await seed()
    for action in GrantLevel:
        scope = await authz.require_kbs(_admin_a(s), [s.kb_a], action)
        assert scope.kb_ids == [s.kb_a] and scope.action == action


async def test_user_reads_and_writes_but_never_manages(authz, seed) -> None:
    """用户可读可写（上传），但 MANAGE 仅管理员。"""
    s = await seed()
    alice = _user_a(s)
    for action in (GrantLevel.READ, GrantLevel.WRITE):
        scope = await authz.require_kbs(alice, [s.kb_a], action)
        assert scope.kb_ids == [s.kb_a]
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(alice, [s.kb_a], GrantLevel.MANAGE)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_role_in_context_is_rederived_from_membership(authz, seed) -> None:
    """零信任：请求上下文里伪造管理员角色无效，角色以库里的成员记录为准。"""
    s = await seed()
    forged = _ctx(s.alice, s.ws_a, Role.WORKSPACE_ADMIN)
    scope = await authz.require_kbs(forged, [s.kb_a], GrantLevel.WRITE)
    assert scope.context.role == Role.USER
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(forged, [s.kb_a], GrantLevel.MANAGE)
    assert exc.value.code == "FORBIDDEN"
    # 后台复验（recheck_actor）同样只认库里的记录。
    with pytest.raises(DomainError) as exc_recheck:
        await authz.recheck_actor(s.ws_a, s.alice, [s.kb_a], GrantLevel.MANAGE)
    assert exc_recheck.value.code == "FORBIDDEN"


async def test_only_admins_may_create_knowledge_bases(authz, seed) -> None:
    """建库仅管理员；用户伪造管理员角色也过不了（以库里的成员记录复核）。"""
    s = await seed()
    await authz.require_can_create_knowledge_base(_admin_a(s))
    with pytest.raises(DomainError) as exc:
        await authz.require_can_create_knowledge_base(_user_a(s))
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
    with pytest.raises(DomainError) as forged_exc:
        await authz.require_can_create_knowledge_base(_ctx(s.bob, s.ws_a, Role.WORKSPACE_ADMIN))
    assert forged_exc.value.code == "FORBIDDEN"


# ── 三、跨工作区隔离 ───────────────────────────────────────────────────


async def test_other_workspaces_kb_is_forbidden(authz, seed) -> None:
    """别的工作区的库 → 403（跨工作区），即使是本工作区的管理员。"""
    s = await seed()
    for workspace_id, admin_id, foreign_kb in (
        (s.ws_a, s.admin_a, s.kb_b),
        (s.ws_b, s.admin_b, s.kb_a),
    ):
        admin = _ctx(admin_id, workspace_id, Role.WORKSPACE_ADMIN)
        for action in GrantLevel:
            with pytest.raises(DomainError) as exc:
                await authz.require_kbs(admin, [foreign_kb], action)
            assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_missing_or_deleted_kb_reads_as_not_found(authz, seed) -> None:
    """已删除的库、不存在的库：404（与「跨工作区 403」区分开，不泄露存在性）。"""
    s = await seed()
    for workspace_id, admin_id in ((s.ws_a, s.admin_a), (s.ws_b, s.admin_b)):
        admin = _ctx(admin_id, workspace_id, Role.WORKSPACE_ADMIN)
        for kb_id in (s.deleted_kb, uuid.uuid4()):
            for action in GrantLevel:
                with pytest.raises(DomainError) as exc:
                    await authz.require_kbs(admin, [kb_id], action)
                assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


async def test_kb_request_batch_fails_when_one_kb_is_foreign(authz, seed) -> None:
    """一批里混进别的工作区的库：整批 403，不返回「部分放行」的范围。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(_admin_a(s), [s.kb_a, s.kb_b], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
    # 混进不存在的库：整批 404。
    with pytest.raises(DomainError) as exc_missing:
        await authz.require_kbs(_admin_a(s), [s.kb_a, uuid.uuid4()], GrantLevel.READ)
    assert exc_missing.value.code == "NOT_FOUND" and exc_missing.value.status == 404


async def test_forged_workspace_context_is_forbidden(authz, seed) -> None:
    """A 的成员伪造 workspace_id=B 去访问：403（他在 B 没有成员记录）。"""
    s = await seed()
    for role in (Role.WORKSPACE_ADMIN, Role.USER):
        with pytest.raises(DomainError) as exc:
            await authz.require_kbs(_ctx(s.admin_a, s.ws_b, role), [s.kb_b], GrantLevel.READ)
        assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_recheck_actor_non_member_forbidden(authz, seed) -> None:
    """recheck_actor（后台复验）对非成员 → 403。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.recheck_actor(s.ws_a, s.outsider, [s.kb_a], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


async def test_admin_of_one_workspace_cannot_manage_members_of_another(
    authz, tenancy, seed
) -> None:
    """A 的管理员不能停用 B 的用户：成员变更按库里的记录复核操作者。"""
    s = await seed()
    forged = _ctx(s.admin_a, s.ws_b, Role.WORKSPACE_ADMIN)
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(forged, s.user_b)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
    # B 的用户没有被停用。
    await authz.require_kbs(_ctx(s.user_b, s.ws_b, Role.USER), [s.kb_b], GrantLevel.READ)


# ── 四、成员管理：停用即时生效、最后一位管理员 ─────────────────────────


async def test_disabling_a_member_takes_effect_immediately(
    session_factory, authz, tenancy, seed
) -> None:
    """停用即时生效：停用后立刻 403，恢复后立刻可用。"""
    s = await seed()
    admin_ctx = _admin_a(s)
    alice = _user_a(s)
    await authz.require_kbs(alice, [s.kb_a], GrantLevel.WRITE)

    disabled = await tenancy.remove_member(admin_ctx, s.alice)
    assert disabled.enabled is False

    alice_session = await _add_session(session_factory, s.alice)
    checks = (
        authz.require_kbs(alice, [s.kb_a], GrantLevel.READ),
        authz.recheck_actor(s.ws_a, s.alice, [s.kb_a], GrantLevel.READ),
        authz.resolve(
            AuthPrincipal(user_id=s.alice, auth_session_id=alice_session), s.ws_a, uuid.uuid4()
        ),
    )
    for check in checks:
        with pytest.raises(DomainError) as exc:
            await check
        assert exc.value.code == "FORBIDDEN" and exc.value.status == 403

    restored = await tenancy.set_member_access(admin_ctx, s.alice, enabled=True)
    assert restored.enabled is True
    await authz.require_kbs(alice, [s.kb_a], GrantLevel.WRITE)


async def test_last_admin_cannot_be_disabled_or_demoted(authz, tenancy, seed) -> None:
    """每个工作区至少保留一位启用的管理员。"""
    s = await seed()
    admin_ctx = _admin_a(s)
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(admin_ctx, s.admin_a)
    assert exc.value.code == "INVALID_STATE" and exc.value.status == 409
    with pytest.raises(DomainError) as exc_demoted:
        await tenancy.patch_member(admin_ctx, s.admin_a, RolePatch(role=Role.USER))
    assert exc_demoted.value.code == "INVALID_STATE"
    # 管理员既没被停用，也没被降级。
    await authz.require_kbs(admin_ctx, [s.kb_a], GrantLevel.MANAGE)
    await authz.require_can_create_knowledge_base(admin_ctx)


async def test_second_admin_frees_the_first_one(authz, tenancy, seed) -> None:
    """有第二位管理员接棒后，原管理员才可以被停用 / 降级。"""
    s = await seed()
    admin_ctx = _admin_a(s)
    promoted = await tenancy.patch_member(admin_ctx, s.alice, RolePatch(role=Role.WORKSPACE_ADMIN))
    assert promoted.role == Role.WORKSPACE_ADMIN
    demoted = await tenancy.patch_member(admin_ctx, s.admin_a, RolePatch(role=Role.USER))
    assert demoted.role == Role.USER
    # 现在只剩一位管理员（alice）：她也不能再被停用。
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(_ctx(s.alice, s.ws_a, Role.WORKSPACE_ADMIN), s.alice)
    assert exc.value.code == "INVALID_STATE"


async def test_only_admins_manage_members(tenancy, seed) -> None:
    """成员管理仅管理员；用户伪造管理员角色也过不了。"""
    s = await seed()
    alice = _user_a(s)
    with pytest.raises(DomainError) as exc:
        await tenancy.list_members(alice, limit=20, cursor=None)
    assert exc.value.code == "FORBIDDEN"

    forged = _ctx(s.alice, s.ws_a, Role.WORKSPACE_ADMIN)
    changes = (
        tenancy.remove_member(forged, s.bob),
        tenancy.patch_member(forged, s.bob, RolePatch(role=Role.WORKSPACE_ADMIN)),
        tenancy.set_member_access(forged, s.bob, enabled=False),
    )
    for change in changes:
        with pytest.raises(DomainError) as exc_change:
            await change
        assert exc_change.value.code == "FORBIDDEN"


# ── 五、运行 / 审计隔离 ────────────────────────────────────────────────


async def test_get_run_admin_sees_any(run_port, runtime, seed) -> None:
    """管理员可查本工作区任意运行。"""
    s = await seed()
    run = await run_port.start(RunStartSpec(context=_user_a(s, s.bob), kind=RunKind.INGEST))
    view = await runtime.get_run(_admin_a(s), run.run_id)
    assert view.run_id == run.run_id


async def test_get_run_user_only_own(run_port, runtime, seed) -> None:
    """用户仅能查本人发起的运行，查他人 → 403。"""
    s = await seed()
    own = await run_port.start(RunStartSpec(context=_user_a(s), kind=RunKind.INGEST))
    other = await run_port.start(RunStartSpec(context=_user_a(s, s.bob), kind=RunKind.INGEST))

    await runtime.get_run(_user_a(s), own.run_id)
    with pytest.raises(DomainError) as exc:
        await runtime.get_run(_user_a(s), other.run_id)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_get_run_cross_workspace_not_found(run_port, runtime, seed) -> None:
    """跨工作区查运行 → 404，不泄露存在性。"""
    s = await seed()
    run = await run_port.start(RunStartSpec(context=_user_a(s), kind=RunKind.INGEST))
    with pytest.raises(DomainError) as exc:
        await runtime.get_run(_ctx(s.admin_b, s.ws_b, Role.WORKSPACE_ADMIN), run.run_id)
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


async def test_list_audit_admin_only(run_port, runtime, seed) -> None:
    """审计日志仅管理员可查；用户 → 403。"""
    s = await seed()
    await run_port.audit(
        AuditEventInput(
            context=_admin_a(s),
            action="MEMBER_ADDED",
            outcome=AuditOutcome.SUCCESS,
            target_type="MEMBER",
        )
    )

    page = await runtime.list_audit_events(
        _admin_a(s), limit=20, cursor=None, run_id=None, action=None, from_at=None, to_at=None
    )
    assert len(page.items) == 1

    with pytest.raises(DomainError) as exc:
        await runtime.list_audit_events(
            _user_a(s), limit=20, cursor=None, run_id=None, action=None, from_at=None, to_at=None
        )
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
