"""模型配置、探测结果、运行凭据与 Embedding 迁移计划。"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, SecretStr

from pyknora.contracts.common import Time
from pyknora.contracts.enums import ModelConfigStatus, ModelType
from pyknora.contracts.errors import FailureView


class ModelConfigInput(BaseModel):
    provider: str
    endpoint: str
    model_name: str
    api_key: SecretStr
    timeout_ms: int


class ProbeResult(BaseModel):
    ok: bool
    latency_ms: int
    checked_at: Time
    embedding_dimension: int | None = None
    failure: FailureView | None = None


class ModelConfigView(BaseModel):
    model_config_id: uuid.UUID
    workspace_id: uuid.UUID
    model_type: ModelType
    config_version: int
    provider: str
    endpoint: str
    model_name: str
    api_key_masked: str
    timeout_ms: int
    status: ModelConfigStatus
    last_probe: ProbeResult | None = None


class ModelConfigSlotsView(BaseModel):
    items: list[ModelConfigView] = Field(default_factory=list)


class ModelRuntime(BaseModel):
    """短生命周期运行凭据；api_key 用 SecretStr，禁止明文序列化与日志。"""

    workspace_id: uuid.UUID
    model_config_id: uuid.UUID
    model_type: ModelType
    config_version: int
    provider: str
    endpoint: str
    model_name: str
    api_key: SecretStr
    timeout_ms: int
    embedding_dimension: int | None = None


class EmbeddingMigrationPlan(BaseModel):
    plan_id: uuid.UUID
    workspace_id: uuid.UUID
    from_config_id: uuid.UUID
    to_config_id: uuid.UUID
    active_version_snapshot_sha256: str
    created_at: Time
