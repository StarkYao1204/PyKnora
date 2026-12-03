"""入库 Worker 任务编排：领取 → 失效门禁 → 状态机 → 阶段上报 → 串起流水线。

边界：
- 本模块只做**编排**，不实现任务表、不发队列、不连数据库。任务状态推进与
  阶段上报通过本地 Protocol 注入（``JobControl``），实现由装配层/worker 提供。
- 不改 ``contracts/``：``JobStatus`` / ``IngestStage`` / ``JobPayloadV1`` /
  ``AttemptRef`` 用真实契约类型，其余编排所需的端口在本文件内声明。
- 发布（``PublishPort``）已接通：索引写入成功后在同一事务里 ``activate_version``
  切生效版本；不注入 publisher 时只上报 PUBLISH 阶段、跳过切换（供 Fake 装配用）。
  切换失败与索引一并回滚，旧版本继续服务。
- 版本判定（``VersionJudgePort``）仍留注入位不调用：``JobPayloadV1`` 缺
  ``document_name`` / ``content_sha256``，去重判定入参凑不齐；它只是省掉重复文件
  的优化，不挡主链。

事务：本模块不 commit、不 rollback。``tx`` 由调用方传入并贯穿所有端口调用，
任一步失败整体回滚，索引与状态都不留半成品。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from pyknora.contracts.enums import IngestStage, JobStatus, JobType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import Chunker, ChunkPolicy, DocumentParser
from pyknora.contracts.knowledge import (
    AttemptRef,
    JobPayloadV1,
    PublishPort,
    VersionJudgePort,
    VersionRef,
)
from pyknora.contracts.models import ModelProviderPort
from pyknora.contracts.retrieval import IndexWritePort

from .chunk_store import ChunkStore
from .chunking import chunk_policy_for
from .service import Tokenizer, ingest_entries

# ── 本地编排端口（不放 contracts，避免改共享文件）──────────────────────────


class JobControl(Protocol):
    """任务状态与阶段的写入口；实现方负责条件更新，防过期任务覆盖新尝试。"""

    def claim(self, payload: JobPayloadV1, tx: object) -> Awaitable[AttemptRef | None]:
        """条件更新领取任务；工作区/库/文档/尝试号任一失效返回 None（不执行）。"""
        ...

    def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> Awaitable[None]:
        """上报当前阶段进度。"""
        ...

    def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> Awaitable[None]:
        """终结本次尝试；reason 为失败时的可读原因。"""
        ...


class GenerationResolver(Protocol):
    """取当前生效索引代次；归 C 的 GenerationPort，A 不自己造代次。"""

    def active_generation(self, payload: JobPayloadV1, tx: object) -> Awaitable[uuid.UUID]: ...


class SourceBytes(Protocol):
    """取原始文件字节；实现方按 payload 的目标版本读取。"""

    def fetch(self, payload: JobPayloadV1, tx: object) -> Awaitable[bytes]: ...


# ── 编排结果与依赖 ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class TaskOutcome:
    """一次尝试的结论，供 Worker / 测试断言，不写库。"""

    status: JobStatus
    written: int = 0
    reason: str | None = None
    stages: tuple[IngestStage, ...] = ()


@dataclass(frozen=True)
class TaskDeps:
    """全部依赖由装配层注入；单元测试用 Fake 替换，不起数据库。"""

    ctx: AuthContext
    parser: DocumentParser
    chunker: Chunker
    policy: ChunkPolicy
    model_provider: ModelProviderPort
    index_writer: IndexWritePort
    job_control: JobControl
    generation_resolver: GenerationResolver
    source_bytes: SourceBytes
    tokenize: Tokenizer
    # 版本判定仍留位不调用（JobPayloadV1 缺 document_name/content_sha256）；
    # 发布已接通：注入 PublishPort 后，在索引写入成功、同一事务内切换生效版本。
    version_judge: VersionJudgePort | None = None
    publisher: PublishPort | None = None
    # 切片正文存储：注入后 Worker 会在 CHUNK 之后把正文落 document_chunks。
    # 默认 None 是为了让既有单测（只关心索引与状态机）零改动通过。
    chunk_store: ChunkStore | None = None


# ── 主流程 ──────────────────────────────────────────────────────────────


async def run_ingest_file(payload: JobPayloadV1, deps: TaskDeps, tx: object) -> TaskOutcome:
    """执行一个 INGEST_FILE 任务尝试，返回状态结论；异常不外抛，统一转成 FAILED。

    状态机：QUEUED → RUNNING → SUCCEEDED / FAILED；领取失败 → CANCELLED（不发布）。
    阶段：FETCH → PARSE → CHUNK → EMBED → INDEX → PUBLISH → DONE。
    """
    if payload.job_type is not JobType.INGEST_FILE:
        return TaskOutcome(
            status=JobStatus.CANCELLED,
            reason=f"不是 INGEST_FILE 任务：{payload.job_type.value}",
        )

    # 领取失败 = 工作区/库/文档/尝试号失效：终止且不发布（失效门禁）。
    attempt = await deps.job_control.claim(payload, tx)
    if attempt is None:
        return TaskOutcome(status=JobStatus.CANCELLED, reason="任务尝试已失效，拒绝执行与发布")

    seen: list[IngestStage] = []

    async def mark(stage: IngestStage) -> None:
        seen.append(stage)
        await deps.job_control.stage(attempt, stage, tx)

    try:
        await mark(IngestStage.FETCH)
        raw = await deps.source_bytes.fetch(payload, tx)

        await mark(IngestStage.PARSE)
        parsed = await deps.parser.parse(deps.ctx, raw, SourceType.FILE)

        await mark(IngestStage.CHUNK)
        # PDF/DOCX 抽出的文本没有 # 标题，SECTION 策略会静默退化为按行切；
        # 先按正文结构校正策略，让行为可预期。
        policy = chunk_policy_for(parsed, deps.policy)
        chunks = await deps.chunker.chunk(deps.ctx, parsed, policy)

        # payload 的四个归属字段构造 VersionRef；INGEST_FILE 的 validator 已保证非空。
        # 提前到 CHUNK 之后构造：切片正文落库要立刻用它算 chunk_id 与填归属列。
        ref = VersionRef(
            workspace_id=payload.workspace_id,
            kb_id=payload.kb_id,
            document_id=payload.document_id,
            version_id=payload.version_id,
        )

        # 正文落库与索引写入共用同一个 tx：任一步失败，正文与索引一起回滚，
        # 不会出现「引用能查到正文、检索却搜不到」的半成品状态。
        # 顺序放在 EMBED 之前：正文落库是纯本地动作，先做；嵌入要调外部 API，
        # 万一失败，事务回滚会连带把正文一起撤掉，不留脏数据。
        if deps.chunk_store is not None:
            await deps.chunk_store.save(tx, ref, chunks, parsed)

        await mark(IngestStage.EMBED)
        generation_id = await deps.generation_resolver.active_generation(payload, tx)

        await mark(IngestStage.INDEX)
        written = await ingest_entries(
            deps.ctx,
            ref,
            attempt,
            generation_id,
            chunks,
            deps.model_provider,
            deps.tokenize,
            deps.index_writer,
            tx,
        )

        # 先写后发：索引写成功才切生效版本；切换失败由外层事务连带索引一起回滚。
        await mark(IngestStage.PUBLISH)
        if deps.publisher is not None:
            await deps.publisher.activate_version(deps.ctx, ref, tx)

        await mark(IngestStage.DONE)
        await deps.job_control.finish(attempt, JobStatus.SUCCEEDED, None, tx)
        return TaskOutcome(
            status=JobStatus.SUCCEEDED,
            written=written,
            stages=tuple(seen),
        )
    except Exception as exc:  # noqa: BLE001 - 任务边界：任何失败都收敛为 FAILED + 可读原因
        reason = f"{type(exc).__name__}: {exc}"
        await deps.job_control.finish(attempt, JobStatus.FAILED, reason, tx)
        return TaskOutcome(status=JobStatus.FAILED, reason=reason, stages=tuple(seen))


def make_attempt(payload: JobPayloadV1) -> AttemptRef:
    """从载荷构造 AttemptRef；attempt_id 按 (job_id, attempt_no) 稳定推导，重试幂等。"""
    attempt_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"pyknora/attempt/{payload.job_id}/{payload.expected_attempt_no}"
    )
    return AttemptRef(
        workspace_id=payload.workspace_id,
        job_id=payload.job_id,
        attempt_id=attempt_id,
        attempt_no=payload.expected_attempt_no,
        target_id=payload.target_id,
    )


# Worker 入口自动发现用：模块级导出本模块可注册的任务。
TASK_HANDLERS: dict[str, Callable[[JobPayloadV1, TaskDeps, object], Awaitable[TaskOutcome]]] = {
    JobType.INGEST_FILE.value: run_ingest_file,
}
