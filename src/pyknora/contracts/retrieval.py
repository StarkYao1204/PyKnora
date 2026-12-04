"""M5 混合检索与来源定位的契约：索引条目、检索证据、索引代次与迁移，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Sequence
from typing import Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from pyknora.contracts.common import Time
from pyknora.contracts.enums import EmbeddingMigrationStatus, GenerationStatus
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


class CitationView(BaseModel):
    """已验证的引用：只含定位与校验哈希，不含证据正文（Q13 A）。"""

    model_config = ConfigDict(extra="forbid")

    ref: SourceRef
    locator: SourceLocator
    title: str
    rank: StrictInt = Field(ge=1)
    quote_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ConfigFingerprint(BaseModel):
    """索引代次的配置指纹；构成由 retrieval 模块定义，变化即触发新代次全量重建。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_size: StrictInt = Field(ge=1)
    chunk_overlap: StrictInt = Field(ge=0)
    embedding_config_id: uuid.UUID
    preprocessing_version: str
    # 字符预算；旧指纹没有该字段时按 0 处理，新代次由工作区索引配置写入。
    chunk_max_chars: StrictInt = Field(default=0, ge=0)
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


class EmbeddingMigrationView(BaseModel):
    """换 Embedding 配置的迁移计划与进度（D8）。"""

    model_config = ConfigDict(extra="forbid")

    plan_id: uuid.UUID
    kb_id: uuid.UUID
    from_generation_id: uuid.UUID
    to_generation_id: uuid.UUID
    from_config_id: uuid.UUID
    to_config_id: uuid.UUID
    status: EmbeddingMigrationStatus
    job_id: uuid.UUID
    total_documents: StrictInt = Field(ge=0)
    processed_documents: StrictInt = Field(ge=0)
    failed_documents: StrictInt = Field(ge=0)
    error_reason: str | None = None
    created_at: Time
    finished_at: Time | None = None


class RetrievalQuerySettings(BaseModel):
    """查询期参数：保存即生效，下一次检索直接使用。"""

    model_config = ConfigDict(extra="forbid")

    top_k: StrictInt = Field(default=10, ge=1, le=50)
    candidate_pool: StrictInt = Field(default=30, ge=10, le=100)
    rrf_k: StrictInt = Field(default=60, ge=1, le=100)
    vector_weight: StrictFloat = Field(default=1.0, ge=0.0, le=10.0)
    keyword_weight: StrictFloat = Field(default=1.0, ge=0.0, le=10.0)
    min_score: StrictFloat = Field(default=0.0, ge=0.0, le=1.0)
    rrf_min_score: StrictFloat = Field(default=0.0, ge=0.0, le=1.0)
    rerank_enabled: bool = True
    rerank_top_n: StrictInt = Field(default=20, ge=1, le=50)
    rerank_relative_floor: StrictFloat = Field(default=0.0, ge=0.0, le=1.0)
    default_mode: str = Field(default="hybrid", pattern="^(hybrid|vector)$")
    query_rewrite_enabled: bool = False

    @model_validator(mode="after")
    def check_weights(self) -> Self:
        if self.vector_weight == 0 and self.keyword_weight == 0:
            raise ValueError("向量权重与关键词权重不能同时为 0")
        return self


class IndexBuildSettings(BaseModel):
    """索引期参数：保存后需要重建候选代次并激活才生效。"""

    model_config = ConfigDict(extra="forbid")

    chunk_size: StrictInt = Field(default=400, ge=1, le=2000)
    chunk_overlap: StrictInt = Field(default=0, ge=0, le=1000)
    max_chars: StrictInt = Field(default=800, ge=100, le=20000)
    preprocessing_version: str = Field(default="v1", min_length=1, max_length=32)
    embedding_config_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def check_overlap(self) -> Self:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("切片重叠必须小于切片大小")
        return self


class RetrievalSettingsView(BaseModel):
    """工作区检索设置聚合视图。"""

    model_config = ConfigDict(extra="forbid")

    query: RetrievalQuerySettings = Field(default_factory=RetrievalQuerySettings)
    index: IndexBuildSettings = Field(default_factory=IndexBuildSettings)
    rebuild_required: bool = False
    updated_at: Time | None = None


class IndexRebuildPlan(BaseModel):
    """索引重建计划与进度。"""

    model_config = ConfigDict(extra="forbid")

    plan_id: uuid.UUID
    kb_id: uuid.UUID
    status: str
    progress: StrictFloat = Field(default=0.0, ge=0.0, le=1.0)
    total_documents: StrictInt = Field(default=0, ge=0)
    processed_documents: StrictInt = Field(default=0, ge=0)
    job_id: uuid.UUID
    error_reason: str | None = None
    created_at: Time
    finished_at: Time | None = None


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
class IndexCleanupPort(Protocol):
    """删除清理用的索引回收端口：按文档或知识库分批删索引条目（D7）。"""

    def delete_scope(
        self,
        *,
        workspace_id: uuid.UUID,
        kb_id: uuid.UUID,
        document_id: uuid.UUID | None,
        limit: int,
        tx: object,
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
        self,
        scope: ActiveScope,
        query: str,
        budget: ExecutionBudget,
        settings: RetrievalQuerySettings | None = None,
    ) -> Awaitable[list[Evidence]]: ...
