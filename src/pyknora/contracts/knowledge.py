"""M3 知识库与文档生命周期的契约：文档版本引用、切片引用与原文定位，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from typing import Literal, Protocol, Self, runtime_checkable
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)

from pyknora.contracts.common import Ack, Time
from pyknora.contracts.enums import ActorType, JobType, VersionVerdict
from pyknora.contracts.identity import AuthContext, AuthorizedScope


class VersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID


class SourceRef(VersionRef):
    chunk_id: UUID


class SourceLocator(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["PDF_PAGE", "SECTION", "TEXT_LINES", "WEB_SECTION"]
    page_no: StrictInt | None = Field(default=None, ge=1)
    page_end: StrictInt | None = Field(default=None, ge=1)
    bbox: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat] | None = None
    section_path: list[str] | None = None
    anchor: str | None = None
    line_start: StrictInt | None = Field(default=None, ge=1)
    line_end: StrictInt | None = Field(default=None, ge=1)
    source_url: str | None = None

    @model_validator(mode="after")
    def check_location(self) -> Self:
        if self.kind == "PDF_PAGE":
            if self.page_no is None:
                raise ValueError("PDF_PAGE requires page_no")
            if self.page_end is not None and self.page_end < self.page_no:
                raise ValueError("page_end must be at or after page_no")
        if self.kind in {"SECTION", "WEB_SECTION"} and not self.section_path:
            raise ValueError("Section locations require section_path")
        if self.kind == "WEB_SECTION" and not self.source_url:
            raise ValueError("WEB_SECTION requires source_url")
        if self.kind == "TEXT_LINES":
            if self.line_start is None or self.line_end is None:
                raise ValueError("TEXT_LINES requires line_start and line_end")
            if self.line_end < self.line_start:
                raise ValueError("line_end must be at or after line_start")
        if self.bbox is not None and any(not 0 <= value <= 1 for value in self.bbox):
            raise ValueError("bbox coordinates must be between 0 and 1")
        return self


class AttemptRef(BaseModel):
    """一次入库任务尝试的归属与序号，供条件更新防过期发布。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    job_id: UUID
    attempt_id: UUID
    attempt_no: StrictInt = Field(ge=1)
    target_id: UUID


class JobPayloadV1(BaseModel):
    """入库/清理任务载荷；幂等键由 job_id + expected_attempt_no 等组成，不内嵌正文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    job_type: JobType
    workspace_id: UUID
    job_id: UUID
    request_id: UUID
    actor_id: UUID
    actor_type: ActorType
    expected_attempt_no: StrictInt = Field(ge=1)
    target_id: UUID
    kb_id: UUID | None = None
    document_id: UUID | None = None
    version_id: UUID | None = None
    url_import_id: UUID | None = None

    @model_validator(mode="after")
    def check_job_type_fields(self) -> Self:
        if self.job_type == JobType.INGEST_FILE:
            if not (self.kb_id and self.document_id and self.version_id):
                raise ValueError("INGEST_FILE requires kb_id, document_id, and version_id")
        elif self.job_type == JobType.FETCH_URL:
            if not (self.kb_id and self.url_import_id):
                raise ValueError("FETCH_URL requires kb_id and url_import_id")
        elif self.job_type == JobType.CLEANUP_VERSION:
            if not (self.kb_id and self.document_id and self.version_id):
                raise ValueError("CLEANUP_VERSION requires kb_id, document_id, and version_id")
        elif self.job_type == JobType.CLEANUP_DOCUMENT:
            if not (self.kb_id and self.document_id):
                raise ValueError("CLEANUP_DOCUMENT requires kb_id and document_id")
        elif self.job_type == JobType.CLEANUP_KB and not self.kb_id:
            raise ValueError("CLEANUP_KB requires kb_id")
        elif self.job_type == JobType.MIGRATE_EMBEDDING and not self.kb_id:
            raise ValueError("MIGRATE_EMBEDDING requires kb_id")
        elif self.job_type == JobType.REBUILD_INDEX and not self.kb_id:
            raise ValueError("REBUILD_INDEX requires kb_id")
        return self


class HighlightRange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        if self.end < self.start:
            raise ValueError("end must be >= start")
        return self


class SourceExcerpt(BaseModel):
    """引用原文片段（二次鉴权通过后返回）。"""

    model_config = ConfigDict(extra="forbid")

    ref: SourceRef
    title: str
    locator: SourceLocator
    text: str
    highlight_ranges: list[HighlightRange] = Field(default_factory=list)
    # 本次返回正文的 SHA-256；历史引用凭它做「内容未变」复核。
    quote_hash: str | None = None


class ActiveScope(BaseModel):
    """授权范围 + 当前生效版本集合，检索与引用过滤的依据。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scope: AuthorizedScope
    active_version_ids: frozenset[UUID] = Field(default_factory=frozenset)


class VersionDecision(BaseModel):
    """版本判定结论（FR-S1-02）：同哈希 UNCHANGED，异哈希 CHANGED，无命中 NEW。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verdict: VersionVerdict
    document_id: UUID | None = None
    version_id: UUID | None = None
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@runtime_checkable
class ContentReader(Protocol):
    def active_scope(
        self, scope: AuthorizedScope, tx: object | None = None
    ) -> Awaitable[ActiveScope]: ...

    def get_excerpt(
        self, ctx: AuthContext, source_ref: SourceRef, *, quote_hash: str | None = None
    ) -> Awaitable[SourceExcerpt]: ...


@runtime_checkable
class ContentMaintenance(Protocol):
    """删除后的清理任务登记与投递（D7）。

    ``schedule_*`` 在调用方事务内写任务行并返回载荷；``dispatch`` 在事务提交后
    尽力投递（失败留给巡检补投）。实现归 ingestion 模块，由装配层注入知识服务。
    """

    def schedule_document_cleanup(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        document_id: uuid.UUID,
        tx: object | None = None,
    ) -> Awaitable[JobPayloadV1]: ...

    def schedule_kb_cleanup(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        tx: object | None = None,
    ) -> Awaitable[JobPayloadV1]: ...

    def dispatch(self, payload: JobPayloadV1) -> Awaitable[None]: ...


@runtime_checkable
class VersionJudgePort(Protocol):
    def judge_version(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        document_name: str,
        content_sha256: str,
        tx: object,
    ) -> Awaitable[VersionDecision]: ...


@runtime_checkable
class PublishPort(Protocol):
    def activate_version(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Awaitable[Ack]: ...


@runtime_checkable
class VersionStatusPort(Protocol):
    """文档版本状态的写入口：由入库流水线驱动，表归 knowledge 模块。

    - ``mark_parsing``：领取任务后 QUEUED / PARSING → PARSING
    - ``mark_queued``：等待重试、手动重试或重新上传时 → QUEUED
    - ``mark_failed``：确定性失败或重试耗尽 → FAILED

    READY 由 ``PublishPort.activate_version`` 负责，不在这里。
    """

    def mark_parsing(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Awaitable[Ack]: ...

    def mark_queued(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Awaitable[Ack]: ...

    def mark_failed(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Awaitable[Ack]: ...


class KbView(BaseModel):
    """知识库视图 DTO；service 层对外只返回此 DTO，绝不返回 ORM 实体。"""

    model_config = ConfigDict(extra="forbid")

    kb_id: UUID
    workspace_id: UUID
    name: str
    description: str | None = None
    created_at: Time
    # 个人知识库归属人；管理员列表据此显示「归属：xxx」。
    owner_user_id: UUID | None = None
    owner_display_name: str | None = None


class EnsurePersonalKbResult(BaseModel):
    """确保当前用户个人知识库存在的结果。"""

    model_config = ConfigDict(extra="forbid")

    kb_id: UUID
    name: str
    created: bool = False


class DocumentView(BaseModel):
    """逻辑文档视图 DTO；service 层对外只返回此 DTO（不泄露 deleted_at 内部状态）。

    ``owner_user_id`` 是文档归属人：普通用户只能看到归属人是自己的文档，管理员看得到全部。
    归属人等于所属知识库的归属人；存量数据在归属人上线之前入库的，归属人为空，只对管理员可见。
    """

    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    kb_id: UUID
    workspace_id: UUID
    title: str
    source_type: str
    owner_user_id: UUID | None = None
    # 冗余的库归属人，供前端按「库归属人」展示与校验；不改变文档归属语义。
    kb_owner_user_id: UUID | None = None
    active_version_id: UUID | None = None
    created_at: Time


class VersionView(BaseModel):
    """文档版本视图 DTO；status 存 VersionStatus.value 字符串，枚举转换在业务层完成。"""

    model_config = ConfigDict(extra="forbid")

    version_id: UUID
    document_id: UUID
    version_no: int
    content_sha256: str
    status: str
    created_at: Time
    # 是否为文档当前生效版本（由 active_version_id 指针计算）。
    is_active: bool = False
