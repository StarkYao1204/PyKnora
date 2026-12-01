"""知识库、文档版本、任务、SourceRef/Locator。

B 域公开数据形状（字段规范 §3.1/§3.4）。
本期范围（精简方案 P0）：知识库、文档、版本、来源归档、切片、入库/删除任务。
URL 导入、页质量记录、迁移映射不在本期，待后续扩展。

对应规范：《02-统一数据与字段规范》§3.1、§3.4。

状态：dataclass 先行（可运行）。后续切换 Pydantic 时补充的校验规则见各字段注释。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .common import SourceLocator, VersionRef
from .enums import BatchOutcome, JobStatus, SourceType, VersionStatus


# ---------------------------------------------------------------------------
# 知识库
# ---------------------------------------------------------------------------


@dataclass
class KbInput:
    """创建知识库入参（字段规范 §3.1）。

    转 Pydantic：name 必填且去除首尾空白后非空；description 可选。
    """

    name: str
    description: Optional[str] = None


@dataclass
class KbPatch:
    """编辑知识库入参（字段规范 §3.1）。

    PATCH 两字段均可选，但至少提供一项。
    转 Pydantic：加 model_validator 校验「至少一个字段非 None」。
    """

    name: Optional[str] = None
    description: Optional[str] = None


@dataclass
class KbView:
    """知识库视图（字段规范 §3.1）。

    转 Pydantic：workspace_id/kb_id 为 UUID；name/description 非空字符串。
    """

    workspace_id: str
    kb_id: str
    name: str
    description: str = ""
    created_at: str = ""
    updated_at: str = ""


# ---------------------------------------------------------------------------
# 文档与版本
# ---------------------------------------------------------------------------


@dataclass
class DocumentView:
    """文档视图（字段规范 §3.1）。

    管理视图的 status 指最新处理版本；旧版可用时 active_version_id 仍指旧版。
    USE 角色投影为有效版并裁掉失败元数据（由 B 服务层处理）。
    转 Pydantic：status 为 VersionStatus；failure 为可选 FailureView。
    """

    document_id: str
    kb_id: str
    filename: str
    source_type: SourceType = SourceType.FILE
    status: VersionStatus = VersionStatus.QUEUED
    active_version_id: Optional[str] = None
    latest_version_id: Optional[str] = None
    latest_job_id: Optional[str] = None
    failure: Optional[dict] = None
    created_at: str = ""
    updated_at: str = ""


@dataclass
class DocumentVersion:
    """文档版本记录（字段规范 §3.4 持久字段）。

    版本号按文档唯一；活跃版本必须属于该文档。
    转 Pydantic：version_no >= 1；sha256 为 64 位小写十六进制。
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
    failure: Optional[dict] = None


@dataclass
class SourceArchiveView:
    """来源归档视图（字段规范 §3.4 + 精简计划 §2）。

    每个文档版本可追溯来源与哈希。storage_key 是内部不透明键，禁止返回主机路径。
    转 Pydantic：size_bytes >= 0；sha256 校验格式；storage_key 非空。
    """

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str
    source_archive_id: str
    storage_key: str
    filename: str
    media_type: str = ""
    size_bytes: int = 0
    sha256: str = ""


@dataclass
class DocumentChunk:
    """切片（字段规范 §3.4 + 精简计划 §2）。

    键 (version_id, chunk_ordinal) 唯一，以稳定键重试，正文只用于授权处理。
    转 Pydantic：chunk_ordinal >= 1；text 非空；locator 为 SourceLocator。
    """

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str
    chunk_id: str
    chunk_ordinal: int = 1
    text: str = ""
    locator: SourceLocator = field(default_factory=lambda: SourceLocator(kind="TEXT_LINES"))
    attempt_id: str = ""


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------


@dataclass
class IngestionJobView:
    """入库任务视图（字段规范 §3.1）。

    报告阶段、尝试及脱敏失败原因。进度计数针对同一次尝试。
    转 Pydantic：attempt_no >= 1；failure 为可选脱敏 FailureView。
    """

    job_id: str
    run_id: Optional[str] = None
    document_id: Optional[str] = None
    version_id: Optional[str] = None
    attempt_no: int = 1
    status: JobStatus = JobStatus.QUEUED
    stage: str = "QUEUED"
    processed_pages: Optional[int] = None
    total_pages: Optional[int] = None
    failure: Optional[dict] = None
    updated_at: str = ""


@dataclass
class DeletionJobView:
    """删除任务视图（字段规范 §3.1）。

    原件与索引清理完成后才报告成功。
    转 Pydantic：target_type 校验为 WORKSPACE/KNOWLEDGE_BASE/DOCUMENT 之一。
    """

    job_id: str
    target_id: str
    target_type: str = "DOCUMENT"
    status: JobStatus = JobStatus.QUEUED
    failure: Optional[dict] = None
    updated_at: str = ""


@dataclass
class UploadAccepted:
    """上传登记结果（字段规范 §3.1）。"""

    document: DocumentView
    job: IngestionJobView


@dataclass
class BatchDocumentsInput:
    """批量操作入参（字段规范 §3.1）。

    转 Pydantic：document_ids 1~100 且去重；未知/越权成员用统一错误。
    """

    document_ids: list[str] = field(default_factory=list)


@dataclass
class BatchResultItem:
    """批量单项结果（字段规范 §3.1）。"""

    document_id: str
    outcome: BatchOutcome = BatchOutcome.SKIPPED
    job_id: Optional[str] = None
    failure: Optional[dict] = None


@dataclass
class BatchResult:
    """批量操作返回（字段规范 §3.1）。"""

    items: list[BatchResultItem] = field(default_factory=list)
