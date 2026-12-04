"""检索模块拥有的索引代次存储。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.contracts.enums import EmbeddingMigrationStatus, GenerationStatus
from pyknora.shared.db.base import Base


class IndexGeneration(Base):
    __tablename__ = "index_generations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "kb_id", "id", name="uq_index_generations_scope_id"),
        Index(
            "uq_index_generations_active_per_kb",
            "workspace_id",
            "kb_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    config_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    fingerprint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[GenerationStatus] = mapped_column(
        Enum(
            GenerationStatus,
            name="index_generation_status",
            native_enum=False,
            create_constraint=True,
            length=16,
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


GENERATION_VIEW_COLUMNS = (
    IndexGeneration.id.label("generation_id"),
    IndexGeneration.kb_id,
    IndexGeneration.config_fingerprint,
    IndexGeneration.status,
    IndexGeneration.created_at,
    IndexGeneration.activated_at,
)


class WorkspaceRetrievalSetting(Base):
    """工作区级检索参数；缺省时回落到 Settings 中的全局默认值。

    查询期参数保存即生效；索引期参数（``index_*`` 与 ``embedding_config_id``）
    需要重建候选代次并激活后才生效。
    """

    __tablename__ = "retrieval_settings"
    __table_args__ = (
        CheckConstraint("top_k >= 1 AND top_k <= 50", name="ck_retrieval_settings_top_k"),
        CheckConstraint(
            "min_score >= 0 AND min_score <= 1", name="ck_retrieval_settings_min_score"
        ),
        CheckConstraint(
            "rrf_min_score >= 0 AND rrf_min_score <= 1",
            name="ck_retrieval_settings_rrf_min_score",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    min_score: Mapped[float] = mapped_column(Float, nullable=False)
    # 纯 RRF 模式阈值（精排未启用或降级时生效）。
    rrf_min_score: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    candidate_pool: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )
    rrf_k: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    vector_weight: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1"
    )
    keyword_weight: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1"
    )
    rerank_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    rerank_top_n: Mapped[int] = mapped_column(
        Integer, nullable=False, default=20, server_default="20"
    )
    rerank_relative_floor: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    default_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="hybrid", server_default="hybrid"
    )
    query_rewrite_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # ── 索引期参数（需重建后生效）──
    index_chunk_size: Mapped[int] = mapped_column(
        Integer, nullable=False, default=400, server_default="400"
    )
    index_chunk_overlap: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    index_max_chars: Mapped[int] = mapped_column(
        Integer, nullable=False, default=800, server_default="800"
    )
    preprocessing_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="v1", server_default="v1"
    )
    embedding_config_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GenerationMigration(Base):
    """已提交的上线与回滚记录，和代次切换同事务写入。"""

    __tablename__ = "generation_migrations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "kb_id", "from_generation_id"],
            ["index_generations.workspace_id", "index_generations.kb_id", "index_generations.id"],
            name="fk_generation_migrations_from_scope",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "kb_id", "to_generation_id"],
            ["index_generations.workspace_id", "index_generations.kb_id", "index_generations.id"],
            name="fk_generation_migrations_to_scope",
        ),
        CheckConstraint("processed_documents >= 0", name="nonnegative_documents"),
        Index("ix_generation_migrations_scope_finished", "workspace_id", "kb_id", "finished_at"),
    )
    migration_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    from_generation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    to_generation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    from_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    to_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_documents: Mapped[int] = mapped_column(Integer, nullable=False)
    validation: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    operator_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    rollback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class EmbeddingMigration(Base):
    """换 Embedding 配置的迁移计划与进度（D8）。

    ``status=RUNNING`` 时每库唯一，防止同一知识库并发发起两次迁移；
    重建（补跑）复用同一行的候选代次，只更新任务号与计数。
    """

    __tablename__ = "embedding_migrations"
    __table_args__ = (
        Index(
            "uq_embedding_migrations_running_per_kb",
            "workspace_id",
            "kb_id",
            unique=True,
            postgresql_where=text("status = 'RUNNING'"),
            sqlite_where=text("status = 'RUNNING'"),
        ),
        Index("ix_embedding_migrations_scope_created", "workspace_id", "kb_id", "created_at"),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # 迁移类型：EMBEDDING（仅重嵌入）/ FULL（按新切片配置重解析、切片、嵌入）。
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="EMBEDDING", server_default="EMBEDDING"
    )
    from_generation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    to_generation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    from_config_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    to_config_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # 切片配置快照：FULL 重建时记录新旧 profile，便于审计与重跑。
    from_profile: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    to_profile: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[EmbeddingMigrationStatus] = mapped_column(
        Enum(
            EmbeddingMigrationStatus,
            name="embedding_migration_status",
            native_enum=False,
            create_constraint=True,
            length=16,
        ),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    total_documents: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    processed_documents: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_documents: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
