"""M2 模型配置与推理网关的契约：模型配置、探测结果、运行凭据、迁移计划、向量批次，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Sequence
from datetime import UTC, datetime
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

from pyknora.contracts.common import Time
from pyknora.contracts.enums import (
    IndexConsistency,
    ModelConfigSource,
    ModelConfigStatus,
    ModelType,
)
from pyknora.contracts.errors import FailureView
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.runtime import CancelSignal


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


class EffectiveModelConfigView(BaseModel):
    """某个用途当前实际生效的模型配置：区分服务器 env 与管理员手动配置。"""

    model_config = ConfigDict(extra="forbid")

    model_type: ModelType
    ready: bool
    source: ModelConfigSource | None = None
    model_config_id: uuid.UUID | None = None
    config_version: int | None = None
    provider: str | None = None
    model_name: str | None = None
    endpoint: str | None = None
    probe: ProbeResult | None = None
    # 仅 EMBEDDING：生效配置与当前索引代次指纹是否一致。
    index_consistency: IndexConsistency | None = None
    active_generation_id: uuid.UUID | None = None


class EffectiveModelConfigsView(BaseModel):
    items: list[EffectiveModelConfigView] = Field(default_factory=list)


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


_RFC3339_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)


class EmbeddingMigrationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: UUID
    workspace_id: UUID
    from_config_id: UUID
    to_config_id: UUID
    active_version_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: AwareDatetime

    @field_validator("created_at", mode="before")
    @classmethod
    def require_rfc3339_time(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str) or _RFC3339_TIME.fullmatch(value) is None:
            raise ValueError("创建时间必须是带时区的 RFC 3339 时间")
        return value

    @field_validator("created_at")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class EmbeddingBatch(BaseModel):
    """按输入顺序排列的向量和本次使用的配置。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    model_config_id: UUID
    dimension: StrictInt = Field(gt=0)
    vectors: list[list[StrictFloat]]

    @model_validator(mode="after")
    def check_vectors(self) -> Self:
        if any(len(vector) != self.dimension for vector in self.vectors):
            raise ValueError("Embedding 批次的向量维度不一致")
        return self


@runtime_checkable
class ModelConfigPort(Protocol):
    def get_runtime(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[ModelRuntime]: ...

    def switch_active(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        model_config_id: uuid.UUID,
        tx: object,
    ) -> Awaitable[None]:
        """在调用方事务内退役旧 ACTIVE、启用目标配置（索引迁移激活 / 回滚用）。"""
        ...


@runtime_checkable
class ModelProviderPort(Protocol):
    def probe(self, runtime: ModelRuntime) -> Awaitable[ProbeResult]: ...

    def stream_chat(
        self, ctx: AuthContext, input: object, cancel: CancelSignal
    ) -> AsyncIterator[object]: ...

    def embed_texts(
        self,
        ctx: AuthContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[EmbeddingBatch]: ...

    def rerank(
        self, ctx: AuthContext, query: str, candidates: Sequence[object]
    ) -> Awaitable[list[object]]: ...
