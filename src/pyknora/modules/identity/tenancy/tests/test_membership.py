"""成员列表、改角色、启停（移除即停用）、至少一位管理员、单工作区归属。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, RolePatch
from pyknora.modules.identity.accounts.repository import UserRepository
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.repository import MemberRepository
from pyknora.modules.identity.tenancy.schemas import CreateWorkspaceUserInput
from pyknora.shared.security.passwords import verify_password


def _ctx(actor_id: uuid.UUID, ws_id: uuid.UUID, role: Role) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=actor_id,
        workspace_id=ws_id,
        role=role,
        auth_session_id=None,
    )


async def test_list_members_requires_admin(tenancy, seed) -> None:
    _, usr, ws_id = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.list_members(_ctx(usr, ws_id, Role.USER), 20, None)
    assert exc.value.code == "FORBIDDEN"


async def test_list_members_shows_both_roles(tenancy, seed) -> None:
    adm, usr, ws_id = await seed()
    page = await tenancy.list_members(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), 20, None)
    roles = {item.user.user_id: item.role for item in page.items}
    assert roles == {adm: Role.WORKSPACE_ADMIN, usr: Role.USER}
    assert all(item.enabled for item in page.items)


async def test_list_workspaces_only_shows_enabled_memberships(
    tenancy, seed, session_factory
) -> None:
    """停用后不出现在「我的工作区」里；恢复后重新出现。"""
    from pyknora.contracts.identity import AuthPrincipal

    adm, usr, ws_id = await seed()
    admin_ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    principal = AuthPrincipal(user_id=usr, auth_session_id=uuid.uuid4())
    assert [
        item.workspace_id for item in (await tenancy.list_workspaces(principal, 20, None)).items
    ] == [ws_id]
    await tenancy.set_member_access(admin_ctx, usr, enabled=False)
    assert (await tenancy.list_workspaces(principal, 20, None)).items == []
    await tenancy.set_member_access(admin_ctx, usr, enabled=True)
    assert (await tenancy.list_workspaces(principal, 20, None)).items[0].role == Role.USER


async def test_patch_member_role(tenancy, seed) -> None:
    adm, usr, ws_id = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    promoted = await tenancy.patch_member(ctx, usr, RolePatch(role=Role.WORKSPACE_ADMIN))
    assert promoted.role == Role.WORKSPACE_ADMIN
    demoted = await tenancy.patch_member(ctx, usr, RolePatch(role=Role.USER))
    assert demoted.role == Role.USER


async def test_patch_member_role_requires_admin(tenancy, seed) -> None:
    _, usr, ws_id = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.patch_member(
            _ctx(usr, ws_id, Role.USER), usr, RolePatch(role=Role.WORKSPACE_ADMIN)
        )
    assert exc.value.code == "FORBIDDEN"


async def test_remove_member_disables_instead_of_deleting(tenancy, seed, session_factory) -> None:
    """移除成员 = 停用：成员行还在（账号仍属这个工作区），只是失去访问权。"""
    adm, usr, ws_id = await seed()
    removed = await tenancy.remove_member(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), usr)
    assert removed.enabled is False
    assert removed.role == Role.USER
    async with session_factory() as session:
        assert await session.get(WorkspaceMember, (ws_id, usr)) is not None
    # 停用后可以恢复。
    restored = await tenancy.set_member_access(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), usr, enabled=True
    )
    assert restored.enabled is True


async def test_remove_last_admin_forbidden(tenancy, seed) -> None:
    adm, _, ws_id = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), adm)
    assert exc.value.code == "INVALID_STATE"


async def test_demotion_checks_current_administrator_role(tenancy, seed) -> None:
    """把别人提升为管理员后自己降级；此后的管理操作按「库里的当前角色」拒绝。"""
    adm, usr, ws_id = await seed()
    admin_ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    with pytest.raises(DomainError) as last_admin:
        await tenancy.patch_member(admin_ctx, adm, RolePatch(role=Role.USER))
    assert last_admin.value.code == "INVALID_STATE"

    await tenancy.patch_member(admin_ctx, usr, RolePatch(role=Role.WORKSPACE_ADMIN))
    await tenancy.patch_member(admin_ctx, adm, RolePatch(role=Role.USER))
    with pytest.raises(DomainError) as stale_context:
        await tenancy.remove_member(admin_ctx, usr)
    assert stale_context.value.code == "FORBIDDEN"


async def test_disabling_the_only_other_admin_is_blocked(tenancy, seed) -> None:
    adm, usr, ws_id = await seed()
    admin_ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    await tenancy.patch_member(admin_ctx, usr, RolePatch(role=Role.WORKSPACE_ADMIN))
    # 两位管理员：停用其中一位可以。
    assert (await tenancy.set_member_access(admin_ctx, usr, enabled=False)).enabled is False
    # 只剩一位启用的管理员：不能再停用，也不能再降级。
    with pytest.raises(DomainError) as exc:
        await tenancy.set_member_access(admin_ctx, adm, enabled=False)
    assert exc.value.code == "INVALID_STATE"
    with pytest.raises(DomainError) as exc:
        await tenancy.patch_member(admin_ctx, adm, RolePatch(role=Role.USER))
    assert exc.value.code == "INVALID_STATE"


async def test_reset_member_password(tenancy, seed, session_factory) -> None:
    adm, usr, ws_id = await seed()
    await tenancy.reset_member_password(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), usr, "a replacement password"
    )
    async with session_factory() as session:
        user = await UserRepository().get_by_id(session, usr)
        assert verify_password("a replacement password", user.password_hash)


async def test_reset_password_of_non_member_is_not_found(tenancy, seed, create_user) -> None:
    adm, _, ws_id = await seed()
    outsider = await create_user("outsider")
    with pytest.raises(DomainError) as exc:
        await tenancy.reset_member_password(
            _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), outsider, "a replacement password"
        )
    assert exc.value.code == "NOT_FOUND"


async def test_create_workspace_user_requires_admin(tenancy, seed) -> None:
    _, usr, ws_id = await seed()
    body = CreateWorkspaceUserInput(username="new-member", password="abcde" * 3, role=Role.USER)
    with pytest.raises(DomainError) as exc:
        await tenancy.create_workspace_user(_ctx(usr, ws_id, Role.USER), body)
    assert exc.value.code == "FORBIDDEN"


async def test_create_workspace_user_is_active_and_can_login(
    tenancy, seed, session_factory
) -> None:
    """管理员建的账号无需审核：建好就是激活状态，并加入本工作区。"""
    from pyknora.contracts.enums import UserStatus
    from pyknora.modules.identity.accounts.models import User as UserModel

    adm, _, ws_id = await seed()
    body = CreateWorkspaceUserInput(username="New-Member", password="abcde" * 3, role=Role.USER)
    member = await tenancy.create_workspace_user(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), body)
    assert member.user.username == "new-member"
    assert member.role == Role.USER
    async with session_factory() as session:
        user = await session.get(UserModel, member.user.user_id)
        assert user.status == UserStatus.ACTIVE.value
        assert verify_password("abcde" * 3, user.password_hash)


async def test_create_workspace_user_rejects_taken_username(tenancy, seed) -> None:
    adm, _, ws_id = await seed()
    body = CreateWorkspaceUserInput(username="adm", password="abcde" * 3, role=Role.USER)
    with pytest.raises(DomainError) as exc:
        await tenancy.create_workspace_user(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), body)
    assert exc.value.code == "USERNAME_TAKEN"


async def test_create_user_rolls_back_when_member_insert_fails(
    tenancy, seed, session_factory, monkeypatch
) -> None:
    async def fail_member_insert(self, session, member):
        raise RuntimeError("member insert failed")

    adm, _, ws_id = await seed()
    monkeypatch.setattr(MemberRepository, "add", fail_member_insert)
    body = CreateWorkspaceUserInput(username="new-member", password="abcde" * 3, role=Role.USER)
    with pytest.raises(RuntimeError, match="member insert failed"):
        await tenancy.create_workspace_user(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), body)
    async with session_factory() as session:
        assert await UserRepository().get_by_username(session, body.username) is None


async def test_an_account_belongs_to_exactly_one_workspace(session_factory, seed) -> None:
    """同一个账号加入第二个工作区：数据库唯一约束兜底。"""
    adm, usr, ws_id = await seed()
    async with session_factory() as session:
        session.add(Workspace(workspace_id=uuid.uuid4(), name="another"))
        await session.flush()
        session.add(WorkspaceMember(workspace_id=uuid.uuid4(), user_id=usr, role=Role.USER.value))
        with pytest.raises(IntegrityError):
            await session.flush()
    assert adm and ws_id
