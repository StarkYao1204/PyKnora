"""documents 切片领域模型（dataclass 先行）。

本期（精简方案 P0）只做 TXT/MD 文本解析路径；领域模型承载文档与版本，
供 service / repository 使用。字段语义对齐《02-统一数据与字段规范》§3。

状态：dataclass 先行（可运行）。后续接 DB（SQLAlchemy）时，本文件可替换为
ORM 映射，或保留 dataclass 由 repository 做与 ORM 的互转，契约不变。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from pyknora.contracts.enums import SourceType, VersionStatus


@dataclass
class Document:
    """文档聚合根（字段规范 §3.4 `documents`）。

    - active_version_id 指向当前可用版本；覆盖发布后切换到新版本。
    - deleted_at 非空表示已删除（撤销可见性）。

    转 Pydantic/SQLAlchemy：document_id/kb_id 为 UUID；normalized_name 唯一键
    (workspace_id, normalized_name)。
    """

    workspace_id: str
    kb_id: str
    document_id: str
    filename: str
    normalized_name: str = ""
    active_version_id: Optional[str] = None
    deleted_at: Optional[str] = None


@dataclass
class DocumentVersion:
    """文档版本（字段规范 §3.4 `document_versions`）。

    版本号按文档唯一；活跃版本必须属于该文档。

    转 Pydantic/SQLAlchemy：version_no >= 1 且按文档唯一；sha256 为 64 位小写十六进制。
    """

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str
    version_no: int = 1
    status: VersionStatus = VersionStatus.QUEUED
    source_type: SourceType = SourceType.FILE
    sha256: str = ""
    created_at: str = ""
    published_at: Optional[str] = None
    failure: Optional[dict] = field(default=None)
