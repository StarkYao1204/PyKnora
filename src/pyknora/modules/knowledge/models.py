"""知识域存储模型：知识库、逻辑文档、文档版本与来源追溯（FR-S1-01 / FR-S1-02）。

表结构由 B 自定；跨模块引用（kb_id / document_id / version_id）只存 ID 不建外键，
归属校验由调用方经端口完成（同 identity 的 KbAccess 约定）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.shared.db.base import Base


class KnowledgeBase(Base):
    """工作区下的个人知识库。

    每个用户一个个人知识库：``(workspace_id, owner_user_id)`` 在未删除行上唯一；
    名称不再要求全工作区唯一（不同用户可以有同名个人库）。删除态立即阻断普通访问。
    """

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        Index(
            "uq_knowledge_bases_owner_active",
            "workspace_id",
            "owner_user_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
            sqlite_where=text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
        ),
        Index("ix_knowledge_bases_workspace", "workspace_id"),
    )

    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # 个人知识库归属人；管理员可管理全部用户的库。
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Document(Base):
    """逻辑文档（稳定业务实体）；active_version_id 是发布指针，指向当前生效版本。

    ``owner_user_id`` 是归属人（上传者）：普通用户只看得到自己的文档，管理员看得到全部。
    「同库、同归属人、同文件名」的未删除文档唯一——不同用户上传同名文件互不干扰。
    """

    __tablename__ = "documents"
    __table_args__ = (
        Index(
            "uq_documents_owner_title_active",
            "kb_id",
            "owner_user_id",
            "title",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
            sqlite_where=text("deleted_at IS NULL AND owner_user_id IS NOT NULL"),
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # 为空表示归属人上线之前入库的存量文档，只对管理员可见。
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DocumentVersion(Base):
    """文档版本（内容快照）；同文档同哈希唯一，版本号唯一，防止重复导入产生重复版本。"""

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "content_sha256", name="uq_version_document_hash"),
        UniqueConstraint("document_id", "version_no", name="uq_document_versions_no"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.document_id"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # status 存字符串（契约枚举 VersionStatus 的 .value）；枚举↔字符串的转换在业务层完成，
    # 存储层不 import 契约枚举，避免 ORM 层反向依赖契约（分层单向：models → 无契约依赖）。
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Source(Base):
    """来源追溯记录（Provenance）；locator 存 SourceLocator 序列化，锚点字段预留。"""

    __tablename__ = "sources"

    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    locator: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    imported_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
