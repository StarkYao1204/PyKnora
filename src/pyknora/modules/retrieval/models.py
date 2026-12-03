"""检索模块拥有的索引代次存储。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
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

from pyknora.contracts.enums import GenerationStatus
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
    """工作区级检索参数；缺省时回落到 Settings 中的全局默认值。"""

    __tablename__ = "retrieval_settings"
    __table_args__ = (
        CheckConstraint("top_k >= 1 AND top_k <= 50", name="ck_retrieval_settings_top_k"),
        CheckConstraint(
            "min_score >= 0 AND min_score <= 1", name="ck_retrieval_settings_min_score"
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    min_score: Mapped[float] = mapped_column(Float, nullable=False)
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
