"""ApiResponse、Page、Ack、健康视图。

说明：本文件原职责是「公共包络类型」，但本期 P0 需先冻结 B 域依赖的
稳定引用与任务载荷类型（字段规范 §3.3），故在此一并落地这些跨域类型。
包络类型（ApiResponse/Page/Ack）归 A 域，由 A-01 实现，B 不越界。

对应规范：《02-统一数据与字段规范》§3.3（VersionRef/SourceRef/SourceLocator/
SourceExcerpt/AttemptRef/JobPayloadV1/ActiveScope）。

状态：dataclass 先行（可运行）。后续切换 Pydantic 时的校验规则见各字段注释。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .enums import JobType


@dataclass(frozen=True)
class VersionRef:
    """文档版本的全链路引用（字段规范 §3.3）。

    四个 UUID 缺一不可，单一文档或切片 ID 不足以授权。
    转 Pydantic：四个字段均必填 UUID，可加 `UUID` 类型约束。
    """

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str


@dataclass(frozen=True)
class SourceRef:
    """切片来源引用 = VersionRef + chunk_id（字段规范 §3.3）。"""

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str
    chunk_id: str


@dataclass(frozen=True)
class SourceLocator:
    """原文定位（字段规范 §3.3）。

    本期只保留 TEXT_LINES（TXT/MD 行号锚点）。
    SECTION/WEB_SECTION/PDF_PAGE 属后续扩展，不在本期。
    转 Pydantic：按 kind 做判别联合校验；line_start/line_end >= 1 且 start <= end。
    """

    kind: str  # 本期仅 "TEXT_LINES"
    line_start: int = 1
    line_end: int = 1


@dataclass(frozen=True)
class SourceExcerpt:
    """二次鉴权通过后返回的原文片段（字段规范 §3.3）。

    转 Pydantic：text 非空；highlight_ranges 边界在 text 长度内，且右开区间。
    """

    ref: SourceRef
    title: str
    locator: SourceLocator
    text: str
    highlight_ranges: list[tuple[int, int]] = field(default_factory=list)


@dataclass(frozen=True)
class AttemptRef:
    """任务尝试标识（字段规范 §3.3）。

    持有当前执行权的尝试标识；target 类型从任务读取。
    转 Pydantic：attempt_no >= 1。
    """

    workspace_id: str
    job_id: str
    attempt_id: str
    attempt_no: int
    target_id: str


@dataclass(frozen=True)
class JobPayloadV1:
    """Procrastinate 任务载荷 v1（字段规范 §3.3）。

    载荷只放 ID 与引用，禁止放入文件字节、密钥、正文。
    INGEST_FILE 需 kb/document/version；CLEANUP_* 按目标类型提供对应 ID。
    转 Pydantic：schema_version 恒等于 1；按 job_type 校验必填资源 ID。
    """

    schema_version: int = 1
    job_type: JobType = JobType.INGEST_FILE
    workspace_id: str = ""
    job_id: str = ""
    request_id: str = ""
    actor_id: str = ""
    actor_type: str = "USER"  # USER 或 SERVICE
    expected_attempt_no: int = 1
    target_id: str = ""
    kb_id: Optional[str] = None
    document_id: Optional[str] = None
    version_id: Optional[str] = None
    url_import_id: Optional[str] = None


@dataclass(frozen=True)
class ActiveScope:
    """当前有效版本的过滤视图（字段规范 §3.3）。

    供同一数据库快照内两路检索，避免把全部版本 ID 复制到应用内存。
    本期用「活跃版本条件」占位；具体实现由 B 在 P2/P3 提供真实查询条件。
    转 Pydantic：无额外约束（本类型是查询条件包装，非请求/响应 DTO）。
    """

    workspace_id: str
    kb_ids: tuple[str, ...] = field(default_factory=tuple)
    active_version_ids: tuple[str, ...] = field(default_factory=tuple)
