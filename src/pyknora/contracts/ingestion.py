"""M4 合规采集与解析入库的契约：解析/切片端口与本地 DTO，以及遗留识别质量端口。

只放数据形状和端口签名，不放实现。本模块契约仅依赖 identity 与 enums；
跨模块的类型化调用（版本判定/索引写入/发布/嵌入）在模块层组装，不在此 import。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal, Protocol, Self, runtime_checkable
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from pyknora.contracts.common import Time
from pyknora.contracts.enums import IngestStage, JobStatus, RecognitionSource, SourceType
from pyknora.contracts.identity import AuthContext

CHUNK_ID_NAMESPACE = UUID("9c4f2a1e-7b3d-4f60-9a2c-1d5e8f7b6a43")


def chunk_id_for(generation_id: UUID | None, version_id: UUID, chunk_no: int) -> UUID:
    """切片 ID 的稳定推导：给了代次时按「代次 + 版本 + 序号」隔离。"""
    seed = (
        f"{generation_id}:{version_id}:{chunk_no}"
        if generation_id is not None
        else f"{version_id}:{chunk_no}"
    )
    return uuid5(CHUNK_ID_NAMESPACE, seed)


class ParsedPage(BaseModel):
    """分页文档（如 PDF）的单页文本与字符偏移。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    page_no: StrictInt = Field(ge=1)
    text: str
    char_start: StrictInt = Field(ge=0)
    # 该页正文来源：原生文字层 / OCR / 多模态；TXT/MD 等无页结构时为 None。
    recognition: RecognitionSource | None = None


class ParsedContent(BaseModel):
    """解析出的全文、来源类型与可选页级结构（TXT/MD 为空列表，向后兼容）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    source_type: SourceType
    line_count: StrictInt = Field(ge=0)
    pages: list[ParsedPage] = Field(default_factory=list)
    # 解析过程中的提示（例如被跳过的页码）：随任务详情带给用户，不影响入库结果。
    notes: list[str] = Field(default_factory=list)


class UploadAcceptedResponse(BaseModel):
    """异步入库受理响应：新任务 201（job_status = QUEUED）；幂等命中 200（SKIPPED，job_id 为 None）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID | None = None
    verdict: Literal["NEW", "CHANGED", "UNCHANGED"]
    document_id: UUID
    version_id: UUID
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    job_status: Literal["QUEUED", "SKIPPED"]
    # 本次受理对应的版本号与是否新建版本（复用旧版本时为 false）。
    version_no: StrictInt | None = Field(default=None, ge=1)
    is_new_version: bool = False
    # 需要原样告诉用户的说明（例如「内容与历史版本一致但当前生效的是别的版本」）。
    note: str | None = None


class JobStatusView(BaseModel):
    """GET /ingestion-jobs/{job_id}：入库任务状态、当前阶段与重试信息。

    ``status`` 以任务行为准：等待重试时是 QUEUED，由 ``will_retry`` 与 ``next_retry_at``
    说明这是一次重试而不是首次排队。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID
    status: JobStatus
    stage: IngestStage | None = None
    attempt_no: StrictInt = Field(ge=1)
    # 最新一次尝试的说明：失败时是原因；成功时是给用户的提示（例如 PDF 有若干页没有可提取的文字）。
    failure_reason: str | None = None
    # 错误类别：TRANSIENT / PERMANENT / STUCK / TIMEOUT / QUEUE_UNAVAILABLE。
    error_class: str | None = None
    will_retry: bool = False
    next_retry_at: Time | None = None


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
    """切片策略。

    - ``chunk_size`` / ``chunk_overlap``：按**行**计的上限与重叠。
    - ``max_chars``：单片正文的字符预算。大于 0 时按行累积到预算即断片，超长单行按字符切；
      相邻切片按 ``max_chars // 8`` 个字符重叠，``chunk_overlap`` 行是重叠的下限。
      等于 0 表示不限字符数（纯按行，供测试与兼容旧数据），此时才纯按 ``chunk_overlap`` 行重叠。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_size: StrictInt = Field(ge=1)
    chunk_overlap: StrictInt = Field(ge=0)
    max_chars: StrictInt = Field(default=0, ge=0)
    strategy: Literal["LINES", "SECTION"]

    @model_validator(mode="after")
    def check_overlap(self) -> Self:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


@runtime_checkable
class DocumentParser(Protocol):
    def parse(
        self,
        ctx: AuthContext,
        raw: bytes,
        source_type: SourceType,
        *,
        report: Callable[[IngestStage], Awaitable[None]] | None = None,
    ) -> Awaitable[ParsedContent]: ...


@runtime_checkable
class Chunker(Protocol):
    def chunk(
        self, ctx: AuthContext, parsed: ParsedContent, policy: ChunkPolicy
    ) -> Awaitable[list[TextChunk]]: ...


class RecognitionUnavailable(RuntimeError):
    """识别引擎 / 模型不可用（未安装依赖、未配置或未启用）。"""


@runtime_checkable
class OcrPort(Protocol):
    """图片 → 文字；引擎不可用时抛 ``RecognitionUnavailable``。"""

    def recognize(self, ctx: AuthContext, image: bytes) -> Awaitable[str]: ...


@runtime_checkable
class VisionPort(Protocol):
    """图片 → 版面正文；模型不可用时抛 ``RecognitionUnavailable``。"""

    def recognize(self, ctx: AuthContext, image: bytes) -> Awaitable[str]: ...
