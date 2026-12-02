"""角色、状态、阶段、审核结论等统一枚举。

跨模块共用的枚举集中定义在本文件，各模块契约文件直接引用、不重复定义；
枚举值变更由生产方与直接调用方共同评审（契约即代码，无文档预置）。
"""

from __future__ import annotations

from enum import Enum


# ── identity / models / runtime 模块 ──
class Role(str, Enum):
    WORKSPACE_ADMIN = "WORKSPACE_ADMIN"
    CONTRIBUTOR = "CONTRIBUTOR"
    KNOWLEDGE_USER = "KNOWLEDGE_USER"


class GrantLevel(str, Enum):
    READ = "READ"
    WRITE = "WRITE"
    MANAGE = "MANAGE"


class ModelType(str, Enum):
    CHAT = "CHAT"
    EMBEDDING = "EMBEDDING"
    RERANK = "RERANK"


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


class DeletionTargetType(str, Enum):
    WORKSPACE = "WORKSPACE"
    KNOWLEDGE_BASE = "KNOWLEDGE_BASE"
    DOCUMENT = "DOCUMENT"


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
