"""配置版本：草稿创建加密、版本递增、列表/详情/删除。"""

from __future__ import annotations

import uuid

import pytest
from pydantic import SecretStr

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.enums import ActorType, ModelType, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.model_config import ModelConfigInput


def _ctx(
    adm_id: uuid.UUID, ws_id: uuid.UUID, role: Role = Role.WORKSPACE_ADMIN
) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=adm_id,
        workspace_id=ws_id,
        role=role,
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


async def test_create_draft_encrypts_key(service, workspace) -> None:
    adm, ws_id = await workspace()
    view = await service.create_draft(_ctx(adm, ws_id), ModelType.EMBEDDING, _input())
    assert view.status.value == "DRAFT"
    assert view.config_version == 1
    assert "sk-test-secret-123" not in view.api_key_masked
    assert view.api_key_masked == "sk-***123"


async def test_version_increments(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    v1 = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    v2 = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    assert v1.config_version == 1
    assert v2.config_version == 2


async def test_list_and_get_version(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    created = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    page = await service.list_versions(ctx, ModelType.EMBEDDING, 20, None)
    assert len(page.items) == 1
    got = await service.get_version(ctx, ModelType.EMBEDDING, created.model_config_id)
    assert got.model_config_id == created.model_config_id


async def test_delete_draft_then_missing(service, workspace) -> None:
    adm, ws_id = await workspace()
    ctx = _ctx(adm, ws_id)
    created = await service.create_draft(ctx, ModelType.EMBEDDING, _input())
    await service.delete_version(ctx, ModelType.EMBEDDING, created.model_config_id)
    with pytest.raises(DomainError):
        await service.get_version(ctx, ModelType.EMBEDDING, created.model_config_id)


async def test_list_requires_admin(service, workspace) -> None:
    adm, ws_id = await workspace()
    with pytest.raises(DomainError) as exc:
        await service.list_versions(
            _ctx(adm, ws_id, Role.CONTRIBUTOR), ModelType.EMBEDDING, 20, None
        )
    assert exc.value.code == "FORBIDDEN"
