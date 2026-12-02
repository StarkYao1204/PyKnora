"""探测与激活：未探测不可启用、探测写入维度、激活 retire 旧版本。"""

from __future__ import annotations

import uuid

import pytest
from pydantic import SecretStr

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.enums import ActorType, ModelType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.model_config import ModelConfigInput


def _ctx(adm_id: uuid.UUID, ws_id: uuid.UUID) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=adm_id,
        workspace_id=ws_id,
        role=Role.WORKSPACE_ADMIN,
        auth_session_id=None,
    )


def _input() -> ModelConfigInput:
    return ModelConfigInput(
        provider="mock",
        endpoint="https://example.com/v1",
        model_name="embed-1",
        api_key=SecretStr("sk-test-secret-123"),
        timeout_ms=30_000,
    )


async def test_activate_requires_probe(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    created = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    with pytest.raises(DomainError) as exc:
        await service.activate(ctx, ModelType.EMBEDDING, created.model_config_id)
    assert exc.value.code == "MODEL_PROBE_REQUIRED"


async def test_probe_then_activate(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    created = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    result = await service.probe(ctx, ModelType.EMBEDDING, created.model_config_id)
    assert result.ok is True
    assert result.embedding_dimension == 768
    activated = await service.activate(
        ctx, ModelType.EMBEDDING, created.model_config_id
    )
    assert activated.status.value == "ACTIVE"
    assert activated.last_probe is not None
    assert activated.last_probe.embedding_dimension == 768


async def test_activate_retires_old(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    v1 = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    v2 = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    await service.probe(ctx, ModelType.EMBEDDING, v1.model_config_id)
    await service.probe(ctx, ModelType.EMBEDDING, v2.model_config_id)
    await service.activate(ctx, ModelType.EMBEDDING, v1.model_config_id)
    await service.activate(ctx, ModelType.EMBEDDING, v2.model_config_id)
    got_v1 = await service.get_version(ctx, ModelType.EMBEDDING, v1.model_config_id)
    got_v2 = await service.get_version(ctx, ModelType.EMBEDDING, v2.model_config_id)
    assert got_v1.status.value == "RETIRED"
    assert got_v2.status.value == "ACTIVE"


async def test_list_slots_returns_active_only(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    created = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    await service.probe(ctx, ModelType.EMBEDDING, created.model_config_id)
    await service.activate(ctx, ModelType.EMBEDDING, created.model_config_id)
    slots = await service.list_slots(ctx)
    embedding = [s for s in slots.items if s.model_type == ModelType.EMBEDDING]
    assert len(embedding) == 1
    assert embedding[0].model_config_id == created.model_config_id
