"""角色、状态、阶段、审核结论等统一枚举。

跨模块共用的枚举集中定义在本文件，各模块契约文件直接引用、不重复定义；
枚举值变更由生产方与直接调用方共同评审（契约即代码，无文档预置）。
"""

from __future__ import annotations

from enum import Enum


# ── identity / models / runtime 模块 ──
class Role(str, Enum):
    """两种角色：管理员拥有全部权限；用户可上传、检索、问答，但只看得到自己上传的文档。"""

    WORKSPACE_ADMIN = "WORKSPACE_ADMIN"
    USER = "USER"


class UserStatus(str, Enum):
    """账号状态：自助注册后待审核；管理员通过后才能登录；被拒绝的可重新提交注册。"""

    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"


class GrantLevel(str, Enum):
    READ = "READ"
    WRITE = "WRITE"
    MANAGE = "MANAGE"


class ModelType(str, Enum):
    CHAT = "CHAT"
    EMBEDDING = "EMBEDDING"
    RERANK = "RERANK"
    # 多模态识别（S7）：OCR 走本地 RapidOCR，不占模型配置槽位。
    VISION = "VISION"


class ModelConfigStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"


class RunKind(str, Enum):
    CHAT = "CHAT"
    INGEST = "INGEST"
    URL_IMPORT = "URL_IMPORT"
    CLEANUP = "CLEANUP"
    MODEL_PROBE = "MODEL_PROBE"
    MODEL_CONFIG = "MODEL_CONFIG"
    MIGRATION = "MIGRATION"


class RunStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"


class AuditOutcome(str, Enum):
    SUCCESS = "SUCCESS"
    DENIED = "DENIED"
    ERROR = "ERROR"


class ActorType(str, Enum):
    USER = "USER"
    SERVICE = "SERVICE"


class HealthStatus(str, Enum):
    OK = "OK"
    NOT_READY = "NOT_READY"


# ── knowledge / ingestion 模块 ──
class SourceType(str, Enum):
    FILE = "FILE"
    URL = "URL"


class RecognitionSource(str, Enum):
    NATIVE = "NATIVE"
    OCR = "OCR"
    VISION = "VISION"


class VersionStatus(str, Enum):
    QUEUED = "QUEUED"
    PARSING = "PARSING"
    READY = "READY"
    FAILED = "FAILED"


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class IngestStage(str, Enum):
    QUEUED = "QUEUED"
    FETCH = "FETCH"
    PARSE = "PARSE"
    OCR = "OCR"
    OCR_REVIEW = "OCR_REVIEW"
    VISION = "VISION"
    VISION_REVIEW = "VISION_REVIEW"
    CHUNK = "CHUNK"
    EMBED = "EMBED"
    INDEX = "INDEX"
    PUBLISH = "PUBLISH"
    CLEANUP = "CLEANUP"
    DONE = "DONE"


class UrlStatus(str, Enum):
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    QUEUED = "QUEUED"
    FETCHING = "FETCHING"
    PROCESSING = "PROCESSING"
    DEDUPED = "DEDUPED"
    READY = "READY"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class BatchOutcome(str, Enum):
    ACCEPTED = "ACCEPTED"
    SKIPPED = "SKIPPED"
    REJECTED = "REJECTED"


class JobType(str, Enum):
    INGEST_FILE = "INGEST_FILE"
    FETCH_URL = "FETCH_URL"
    CLEANUP_VERSION = "CLEANUP_VERSION"
    CLEANUP_DOCUMENT = "CLEANUP_DOCUMENT"
    CLEANUP_KB = "CLEANUP_KB"
    CLEANUP_WORKSPACE = "CLEANUP_WORKSPACE"
    MIGRATE_EMBEDDING = "MIGRATE_EMBEDDING"
    # 工作区索引期参数变化后的全量重建：重解析/切片/嵌入并写入候选代次。
    REBUILD_INDEX = "REBUILD_INDEX"


class DeletionTargetType(str, Enum):
    WORKSPACE = "WORKSPACE"
    KNOWLEDGE_BASE = "KNOWLEDGE_BASE"
    DOCUMENT = "DOCUMENT"


class EmbeddingMigrationStatus(str, Enum):
    """索引迁移计划状态：执行中 / 重建完成待校验激活 / 失败。"""

    RUNNING = "RUNNING"
    READY = "READY"
    FAILED = "FAILED"


class RefusalCode(str, Enum):
    """拒答原因：前端据此展示可解释的说明。"""

    NO_EVIDENCE = "NO_EVIDENCE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    CITATIONS_INVALID = "CITATIONS_INVALID"
    NO_CITATION = "NO_CITATION"


class ModelConfigSource(str, Enum):
    ENV = "ENV"
    DB = "DB"


class IndexConsistency(str, Enum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    UNKNOWN = "UNKNOWN"


class QAStage(str, Enum):
    RETRIEVING = "RETRIEVING"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"


class IndexRebuildStatus(str, Enum):
    RUNNING = "RUNNING"
    READY = "READY"
    FAILED = "FAILED"


# ── qa / retrieval 模块 ──
class AnswerKind(str, Enum):
    ANSWER = "ANSWER"
    REFUSAL = "REFUSAL"
    PARTIAL = "PARTIAL"
    NONE = "NONE"


# ── ingestion 模块（识别质量）──
class ReviewVerdict(str, Enum):
    PASS = "PASS"
    FALLBACK = "FALLBACK"
    SKIP_BLANK = "SKIP_BLANK"
    REJECT = "REJECT"


# ── knowledge 模块（版本判定）──
class VersionVerdict(str, Enum):
    NEW = "NEW"
    UNCHANGED = "UNCHANGED"
    CHANGED = "CHANGED"


# ── retrieval 模块（索引代次）──
class GenerationStatus(str, Enum):
    BUILDING = "BUILDING"
    ACTIVE = "ACTIVE"
    FAILED = "FAILED"
    RETIRED = "RETIRED"
