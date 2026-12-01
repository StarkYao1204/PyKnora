"""角色、状态、阶段、审核结论等统一枚举。

本期范围（精简方案 P0）只冻结 B 域知识资产与入库所需的枚举。
OCR / URL 抓取 / 多模态 / 迁移相关的枚举不在本期，待后续扩展再追加，
且只做向后兼容的新增。

对应规范：《02-统一数据与字段规范》§3.2。

状态：dataclass 先行（可运行）。后续切换 Pydantic 时，枚举保持
`str` 基类即可，无需额外校验；如需严格拒绝未知值，可在端口/路由边界
用 `Enum(value)` 显式转换。
"""

from __future__ import annotations

from enum import Enum


class SourceType(str, Enum):
    """文档来源类型。

    - FILE: 本地文件上传
    - URL:  单 URL 导入（本期只登记来源元数据，不做网页抓取）

    转 Pydantic：保持 `str, Enum` 即可；HTTP 边界序列化为成员值字符串。
    """

    FILE = "FILE"
    URL = "URL"


class VersionStatus(str, Enum):
    """文档版本处理状态（字段规范 §3.2）。

    - QUEUED:   已登记，等待处理
    - PARSING:  解析/切片处理中
    - READY:    曾完整通过发布（当前是否可用还需匹配 active_version_id 与未删除条件）
    - FAILED:   处理失败（保留旧版可用）

    转 Pydantic：可在 DocumentVersion 上补充「READY 必须同时满足 active 与未删除」
    的 model_validator 约束。
    """

    QUEUED = "QUEUED"
    PARSING = "PARSING"
    READY = "READY"
    FAILED = "FAILED"


class JobStatus(str, Enum):
    """入库/清理任务状态（字段规范 §3.2）。

    与通用运行的 RunStatus 区分：Job 是业务任务，Run 是执行运行。

    转 Pydantic：无额外约束；终态（SUCCEEDED/FAILED/CANCELLED）不可回退，
    可在 service 层用条件更新保证。
    """

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class JobType(str, Enum):
    """任务类型（字段规范 §3.2）。

    本期只保留本地文件入库与各层清理。FETCH_URL 属 URL 抓取，不在本期。

    转 Pydantic：无额外约束。
    """

    INGEST_FILE = "INGEST_FILE"
    CLEANUP_VERSION = "CLEANUP_VERSION"
    CLEANUP_DOCUMENT = "CLEANUP_DOCUMENT"
    CLEANUP_KB = "CLEANUP_KB"
    CLEANUP_WORKSPACE = "CLEANUP_WORKSPACE"


class BatchOutcome(str, Enum):
    """批量操作单项结果（字段规范 §3.2）。

    转 Pydantic：无额外约束。
    """

    ACCEPTED = "ACCEPTED"
    SKIPPED = "SKIPPED"
    REJECTED = "REJECTED"
