"""入库域存储模型：任务、尝试、原文字节与切片正文（0202 / 0301）。

跨模块只存 ID 不建外键（ADR-0003）；归属校验由调用方经端口完成。
表定义放在名为 ``models`` 的文件里，``shared/db/metadata.py`` 会自动汇总进
``Base.metadata``，无需到中央文件登记。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.shared.db.base import Base


class IngestJob(Base):
    """一次入库/清理任务；idempotency_key 唯一，防重复投递。

    重试口径：``expected_attempt_no`` 是下一次执行应携带的尝试号（每次重排 +1）；
    ``auto_retries`` 只统计自动重试，手动重试会把它清零、重新给一份预算。
    """

    __tablename__ = "ingest_jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_ingest_jobs_idempotency"),
        Index("ix_ingest_jobs_status_updated", "status", "updated_at"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    expected_attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # 每个阶段提交时刷新；巡检据此区分「慢」与「卡死」。
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 排队等待重试时的最早执行时间；None 表示不需要等待。
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_class: Mapped[str | None] = mapped_column(String(32), nullable=True)
    auto_retries: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class JobAttempt(Base):
    """任务的一次执行尝试；unique(job_id, attempt_no) 保证重试幂等。"""

    __tablename__ = "job_attempts"
    __table_args__ = (UniqueConstraint("job_id", "attempt_no", name="uq_job_attempts_no"),)

    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    current_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failure: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # 本次尝试失败的类别：TRANSIENT / PERMANENT / STUCK / TIMEOUT / QUEUE_UNAVAILABLE。
    error_class: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceBlob(Base):
    """文档版本的原始字节；B 的 sources 表只存 locator，不含内容。"""

    __tablename__ = "source_blobs"

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DocumentChunk(Base):
    """单个切片的**精确正文**与原文定位（对应迁移 0301）。

    这张表替代 ``ContentReaderAdapter`` 早先"返回整篇原文"的占位方案：
    引用命中后按 ``chunk_id`` 精确取回该切片文本与 locator。

    设计要点：
    - ``chunk_id`` 由 ``uuid5(version_id:chunk_no)`` 稳定推导，与 ``SourceRef.chunk_id``
      同源；同一版本重跑直接覆盖，天然幂等。
    - ``locator`` 存 ``SourceLocator.model_dump()``：PDF 存页码、纯文本存行号、
      Markdown 存章节路径，前端据此高亮原文。
    - **不存向量、不存关键词 token**：那些在 ``search_entries``，归检索线。
      本表写权归 A，读只经 ``ContentReader`` 端口（禁止其他模块直接 join）。
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "generation_id", "version_id", "chunk_no", name="uq_document_chunks_generation_no"
        ),
        Index("ix_document_chunks_generation_version", "generation_id", "version_id"),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    # 切片所属索引代次：重建期间新旧代次切片共存，旧引用仍能读到旧正文。
    generation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
