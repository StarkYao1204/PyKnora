"""审计查询与筛选。

取消通知（LISTEN/NOTIFY）本期按最小闭环 defer，RunPort.cancel_requested 已
记录取消意图；这里聚焦审计列表的鉴权与 run_id / action / 时间区间筛选。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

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


async def test_list_audit_requires_admin(service, seed) -> None:
    _, con, ws_id, _ = await seed()
    with pytest.raises(DomainError) as exc:
        await service.list_audit_events(
            _ctx(con, ws_id, Role.CONTRIBUTOR), 20, None, None, None, None, None
        )
    assert exc.value.code == "FORBIDDEN"


async def test_list_audit_all(service, seed) -> None:
    adm, _, ws_id, _ = await seed()
    page = await service.list_audit_events(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), 20, None, None, None, None, None
    )
    assert len(page.items) == 2


async def test_list_audit_filter_by_run_id(service, seed) -> None:
    adm, _, ws_id, run_id = await seed()
    page = await service.list_audit_events(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), 20, None, run_id, None, None, None
    )
    assert len(page.items) == 1
    assert page.items[0].action == "INGEST_STARTED"


async def test_list_audit_filter_by_action(service, seed) -> None:
    adm, _, ws_id, _ = await seed()
    page = await service.list_audit_events(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN),
        20,
        None,
        None,
        "MEMBER_ADDED",
        None,
        None,
    )
    assert len(page.items) == 1
    assert page.items[0].action == "MEMBER_ADDED"


async def test_list_audit_filter_by_time(service, seed) -> None:
    adm, _, ws_id, _ = await seed()
    from_at = datetime.now(UTC) - timedelta(days=1)
    to_at = datetime.now(UTC) + timedelta(days=1)
    page = await service.list_audit_events(
        _ctx(adm, ws_id, Role.WORKSPACE_ADMIN), 20, None, None, None, from_at, to_at
    )
    assert len(page.items) == 2
