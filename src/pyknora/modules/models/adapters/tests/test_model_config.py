"""ModelConfigPort 实现：取生效配置并解密密钥。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import ModelType
from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.tenancy.models import Workspace
from pyknora.modules.models.config.models import ModelConfig
from pyknora.shared.security.envelope import derive_master_key, encrypt_secret


async def _seed_active(session_factory) -> uuid.UUID:
    key = derive_master_key("test-master-key")
    ws_id = uuid.uuid4()
    ciphertext = encrypt_secret("sk-test-123", key, 1)
    async with session_factory() as session:
        session.add(Workspace(workspace_id=ws_id, name="ws"))
        session.add(
            ModelConfig(
                model_config_id=uuid.uuid4(),
                workspace_id=ws_id,
                model_type="EMBEDDING",
                config_version=1,
                provider="mock",
                endpoint="https://example.com/v1",
                model_name="embed-1",
                api_key_ciphertext=ciphertext,
                api_key_masked="sk-***-123",
                key_version=1,
                timeout_ms=30_000,
                status="ACTIVE",
                probe_result={"embedding_dimension": 768},
            )
        )
        await session.commit()
    return ws_id


async def test_get_runtime_decrypts_key(session_factory, model_config) -> None:
    ws_id = await _seed_active(session_factory)
    runtime = await model_config.get_runtime(ws_id, ModelType.EMBEDDING)
    assert runtime.api_key.get_secret_value() == "sk-test-123"
    assert runtime.embedding_dimension == 768
    assert runtime.model_name == "embed-1"


async def test_get_runtime_no_active_not_found(session_factory, model_config) -> None:
    with pytest.raises(DomainError) as exc:
        await model_config.get_runtime(uuid.uuid4(), ModelType.EMBEDDING)
    assert exc.value.code == "NOT_FOUND"
