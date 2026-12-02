"""运行查询：ADM 或本人发起者可见，他人 403，跨租户/不存在 404。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext


def _ctx(actor_id: uuid.UUID, ws_id: uuid.UUID, role: Role) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=actor_id,
        workspace_id=ws_id,
        role=role,
        auth_session_id=None,
    )


async def test_get_run_owner(service, seed) -> None:
    _, con, ws_id, run_id = await seed()
    view = await service.get_run(_ctx(con, ws_id, Role.CONTRIBUTOR), run_id)
    assert view.run_id == run_id
    assert view.status.value == "COMPLETED"


async def test_get_run_admin(service, seed) -> None:
    adm, _, ws_id, run_id = await seed()
    view = await service.get_run(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), run_id)
    assert view.run_id == run_id


async def test_get_run_other_forbidden(service, seed) -> None:
    _, _, ws_id, run_id = await seed()
    other = uuid.uuid4()
    with pytest.raises(DomainError) as exc:
        await service.get_run(_ctx(other, ws_id, Role.KNOWLEDGE_USER), run_id)
    assert exc.value.code == "FORBIDDEN"


async def test_get_run_not_found(service, seed) -> None:
    adm, _, ws_id, _ = await seed()
    with pytest.raises(DomainError) as exc:
        await service.get_run(_ctx(adm, ws_id, Role.WORKSPACE_ADMIN), uuid.uuid4())
    assert exc.value.code == "NOT_FOUND"
