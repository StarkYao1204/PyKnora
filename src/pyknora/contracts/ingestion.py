"""M4 合规采集与解析入库的契约：解析/切片端口与本地 DTO，以及遗留识别质量端口。

只放数据形状和端口签名，不放实现。本模块契约仅依赖 identity 与 enums；
跨模块的类型化调用（版本判定/索引写入/发布/嵌入）在模块层组装，不在此 import。
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Literal, Protocol, Self, runtime_checkable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from pyknora.contracts.enums import IngestStage, JobStatus, SourceType
from pyknora.contracts.identity import AuthContext


class ParsedPage(BaseModel):
    """分页文档（如 PDF）的单页文本与字符偏移。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    page_no: StrictInt = Field(ge=1)
    text: str
    char_start: StrictInt = Field(ge=0)


class ParsedContent(BaseModel):
    """解析出的全文、来源类型与可选页级结构（TXT/MD 为空列表，向后兼容）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    source_type: SourceType
    line_count: StrictInt = Field(ge=0)
    pages: list[ParsedPage] = Field(default_factory=list)


class UploadAcceptedResponse(BaseModel):
    """202 Accepted：异步入库受理响应（幂等命中 SKIPPED 时 job_id 为 None）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID | None = None
    verdict: Literal["NEW", "CHANGED", "UNCHANGED"]
    document_id: UUID
    version_id: UUID
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    job_status: Literal["QUEUED", "SKIPPED"]


class JobStatusView(BaseModel):
    """GET /ingestion-jobs/{job_id}：异步入库任务状态与当前阶段。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID
    status: JobStatus
    stage: IngestStage | None = None
    attempt_no: StrictInt = Field(ge=1)
    failure_reason: str | None = None


class TextChunk(BaseModel):
    """切片正文与原始锚点；模块层再映射为 SourceLocator/SearchEntry。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_no: StrictInt = Field(ge=0)
    text: str
    line_start: StrictInt | None = Field(default=None, ge=1)
    line_end: StrictInt | None = Field(default=None, ge=1)
    section_path: list[str] | None = None
    anchor: str | None = None

    @model_validator(mode="after")
    def check_line_bounds(self) -> Self:
        if self.line_start is not None and self.line_end is not None:
            if self.line_end < self.line_start:
                raise ValueError("line_end must be at or after line_start")
        return self


class ChunkPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_size: StrictInt = Field(ge=1)
    chunk_overlap: StrictInt = Field(ge=0)
    strategy: Literal["LINES", "SECTION"]

    @model_validator(mode="after")
    def check_overlap(self) -> Self:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


@runtime_checkable
class DocumentParser(Protocol):
    def parse(
        self, ctx: AuthContext, raw: bytes, source_type: SourceType
    ) -> Awaitable[ParsedContent]: ...


@runtime_checkable
class Chunker(Protocol):
    def chunk(
        self, ctx: AuthContext, parsed: ParsedContent, policy: ChunkPolicy
    ) -> Awaitable[list[TextChunk]]: ...


@runtime_checkable
class PageQualityPort(Protocol):
    def review_ocr(self, page: object, candidate: object, policy: object) -> Awaitable[object]: ...

    def review_vision(
        self, page: object, candidate: object, policy: object
    ) -> Awaitable[object]: ...


@runtime_checkable
class VisionPort(Protocol):
    def recognize(self, ctx: AuthContext, page: object, budget: object) -> Awaitable[object]: ...
