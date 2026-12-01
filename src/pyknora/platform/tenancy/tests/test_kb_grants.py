"""库级授权：grant/revoke、非成员拒绝、撤权即时生效。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.auth import AuthContext, KbGrantInput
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


async def test_put_grant_and_list(tenancy, seed) -> None:
    adm, con, _, ws_id, kb_id = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    grant = await tenancy.put_grant(
        ctx, kb_id, con, KbGrantInput(level=GrantLevel.READ)
    )
    assert grant.level == GrantLevel.READ
    assert grant.user_id == con

    page = await tenancy.list_grants(ctx, kb_id, 20, None)
    assert len(page.items) == 1
    assert page.items[0].user_id == con


async def test_put_grant_requires_admin(tenancy, seed) -> None:
    _, con, _, ws_id, kb_id = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.put_grant(
            _ctx(con, ws_id, Role.CONTRIBUTOR),
            kb_id,
            con,
            KbGrantInput(level=GrantLevel.READ),
        )
    assert exc.value.code == "FORBIDDEN"


async def test_put_grant_non_member_conflict(tenancy, seed, create_user) -> None:
    adm, _, _, ws_id, kb_id = await seed()
    outsider = await create_user("outsider")
    with pytest.raises(DomainError) as exc:
        await tenancy.put_grant(
            _ctx(adm, ws_id, Role.WORKSPACE_ADMIN),
            kb_id,
            outsider,
            KbGrantInput(level=GrantLevel.READ),
        )
    assert exc.value.code == "INVALID_STATE"


async def test_revoke_grant_takes_effect_immediately(tenancy, authz, seed) -> None:
    adm, con, _, ws_id, kb_id = await seed()
    ctx = _ctx(adm, ws_id, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(ctx, kb_id, con, KbGrantInput(level=GrantLevel.READ))

    con_ctx = _ctx(con, ws_id, Role.CONTRIBUTOR)
    scope = await authz.require_kbs(con_ctx, [kb_id], GrantLevel.READ)
    assert scope.kb_ids == [kb_id]

    # 撤权后立即 403
    await tenancy.delete_grant(ctx, kb_id, con)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(con_ctx, [kb_id], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


async def test_delete_grant_requires_admin(tenancy, seed) -> None:
    _, con, _, ws_id, kb_id = await seed()
    with pytest.raises(DomainError):
        await tenancy.delete_grant(_ctx(con, ws_id, Role.CONTRIBUTOR), kb_id, con)
