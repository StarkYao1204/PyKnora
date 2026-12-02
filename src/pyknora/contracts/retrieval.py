"""M5 混合检索与来源定位的契约：索引条目、检索证据、索引代次与迁移，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Sequence
from typing import Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from pyknora.contracts.common import Time
from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import (
    ActiveScope,
    AttemptRef,
    SourceLocator,
    SourceRef,
    VersionRef,
)
from pyknora.contracts.models import EmbeddingMigrationPlan
from pyknora.contracts.runtime import ExecutionBudget


class SearchEntry(BaseModel):
    """单个切片在指定 Embedding 配置下的双索引数据。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ref: SourceRef
    embedding_config_id: uuid.UUID
    dimension: StrictInt = Field(gt=0)
    embedding: list[StrictFloat]
    keyword_tokens: list[str]

    @model_validator(mode="after")
    def check_dimension(self) -> Self:
        if len(self.embedding) != self.dimension:
            raise ValueError("向量维度与索引条目声明不一致")
        return self


class Evidence(BaseModel):
    """检索返回的切片原文、定位与融合分数。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ref: SourceRef
    text: str
    locator: SourceLocator
    title: str
    score: StrictFloat
    rank: StrictInt = Field(ge=1)


class ConfigFingerprint(BaseModel):
    """索引代次的配置指纹；构成由 retrieval 模块定义，变化即触发新代次全量重建。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_size: StrictInt = Field(ge=1)
    chunk_overlap: StrictInt = Field(ge=0)
    embedding_config_id: uuid.UUID
    preprocessing_version: str
    fingerprint_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class GenerationRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: uuid.UUID
    kb_id: uuid.UUID
    generation_id: uuid.UUID


class GenerationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_id: uuid.UUID
    kb_id: uuid.UUID
    config_fingerprint: ConfigFingerprint
    status: GenerationStatus
    created_at: Time
    activated_at: Time | None = None


class ValidationReport(BaseModel):
    """新代次切换前的四项校验结论。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    count_ok: bool
    isolation_ok: bool
    reference_integrity_ok: bool
    sample_search_ok: bool
    passed: bool


class MigrationLogEntry(BaseModel):
    """代次迁移日志（FR-S1-03）：起止、新旧指纹、处理量、校验、操作者与回滚原因。"""

    model_config = ConfigDict(extra="forbid")

    migration_id: uuid.UUID
    kb_id: uuid.UUID
    from_generation_id: uuid.UUID
    to_generation_id: uuid.UUID
    from_fingerprint: ConfigFingerprint
    to_fingerprint: ConfigFingerprint
    started_at: Time
    finished_at: Time
    processed_documents: StrictInt = Field(ge=0)
    validation: ValidationReport
    operator_id: uuid.UUID
    rollback_reason: str | None = None


@runtime_checkable
class IndexWritePort(Protocol):
    def upsert_pending(
        self,
        attempt: AttemptRef,
        generation_id: uuid.UUID,
        entries: Sequence[SearchEntry],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[int]: ...

    def delete_version(
        self, ref: VersionRef, tx: object, generation_id: uuid.UUID | None = None
    ) -> Awaitable[int]: ...


@runtime_checkable
class GenerationPort(Protocol):
    def start_build(
        self, ctx: AuthContext, kb_id: uuid.UUID, fingerprint: ConfigFingerprint, tx: object
    ) -> Awaitable[GenerationView]: ...

    def validate(
        self, ctx: AuthContext, generation_id: uuid.UUID, tx: object
    ) -> Awaitable[ValidationReport]: ...

    def activate(
        self, ctx: AuthContext, kb_id: uuid.UUID, generation_id: uuid.UUID, tx: object
    ) -> Awaitable[GenerationView]: ...

    def rollback(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        to_generation_id: uuid.UUID,
        reason: str,
        tx: object,
    ) -> Awaitable[GenerationView]: ...


@runtime_checkable
class RetrievalPort(Protocol):
    def hybrid_search(
        self, scope: ActiveScope, query: str, budget: ExecutionBudget
    ) -> Awaitable[list[Evidence]]: ...
