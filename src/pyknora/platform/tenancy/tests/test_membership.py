"""成员增删改、ADM 守卫、至少一位管理员与撤权级联。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.auth import AuthContext, KbGrantInput, MemberInput, RolePatch
from pyknora.contracts.enums import ActorType, GrantLevel, Role
from pyknora.contracts.errors import DomainError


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
    _, con, _, ws_id, _ = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.list_members(_ctx(con, ws_id, Role.CONTRIBUTOR), 20, None)
    assert exc.value.code == "FORBIDDEN"


async def test_add_member_and_list(tenancy, seed, create_user) -> None:
    adm, _, _, ws_id, _ = await seed()
    new_uid = await create_user("new")
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    member = await tenancy.add_member(
        ctx, MemberInput(user_id=new_uid, role=Role.CONTRIBUTOR)
    )
    assert member.user.user_id == new_uid
    assert member.role == Role.CONTRIBUTOR

    page = await tenancy.list_members(ctx, 20, None)
    assert len(page.items) == 4  # adm + con + use + new


async def test_add_member_requires_admin(tenancy, seed, create_user) -> None:
    _, con, _, ws_id, _ = await seed()
    new_uid = await create_user("new")
    with pytest.raises(DomainError):
        await tenancy.add_member(
            _ctx(con, ws_id, Role.CONTRIBUTOR),
            MemberInput(user_id=new_uid, role=Role.CONTRIBUTOR),
        )


async def test_add_existing_member_conflict(tenancy, seed) -> None:
    adm, con, _, ws_id, _ = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.add_member(
            _ctx(adm, ws_id, Role.WORKSPACE_ADMIN),
            MemberInput(user_id=con, role=Role.CONTRIBUTOR),
        )
    assert exc.value.code == "INVALID_STATE"


async def test_patch_member_role(tenancy, seed) -> None:
    adm, con, _, ws_id, _ = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    updated = await tenancy.patch_member(ctx, con, RolePatch(role=Role.WORKSPACE_ADMIN))
    assert updated.role == Role.WORKSPACE_ADMIN


async def test_remove_member_cascades_grants(tenancy, seed) -> None:
    adm, con, _, ws_id, kb_id = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    # 先给 con 授权
    await tenancy.put_grant(ctx, kb_id, con, KbGrantInput(level=GrantLevel.READ))
    grants = await tenancy.list_grants(ctx, kb_id, 20, None)
    assert len(grants.items) == 1
    # 移除成员 → 授权级联删除
    await tenancy.remove_member(ctx, con)
    grants_after = await tenancy.list_grants(ctx, kb_id, 20, None)
    assert len(grants_after.items) == 0


async def test_remove_last_admin_forbidden(tenancy, seed) -> None:
    adm, _, _, ws_id, _ = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), adm)
    assert exc.value.code == "INVALID_STATE"


async def test_add_use_member_forces_no_create(tenancy, seed, create_user) -> None:
    adm, _, _, ws_id, _ = await seed()
    new_uid = await create_user("use2")
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    member = await tenancy.add_member(
        ctx, MemberInput(user_id=new_uid, role=Role.KNOWLEDGE_USER, can_create_kb=True)
    )
    assert member.can_create_kb is False


async def test_admin_member_view_can_create_kb_true(tenancy, seed) -> None:
    adm, _, _, ws_id, _ = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    page = await tenancy.list_members(ctx, 20, None)
    adm_view = next(m for m in page.items if m.user.user_id == adm)
    assert adm_view.can_create_kb is True
