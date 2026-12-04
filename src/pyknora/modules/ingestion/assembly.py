"""入库流水线装配入口：把零件装成 ``TaskDeps``，并提供一次端到端可跑的调用。

用途：
- 本地开发 / 单测：默认全部用 devtools 的确定性 Fake 加本文件内的内存实现，
  不连数据库、不接队列。一条任务条进来就能跑完 领取 → 解析 → 切片 → 嵌入 → 写索引。
- 联调 / 生产：``build_ingest_deps`` 的每个零件都可注入覆盖，调用方把 Fake 换成
  真实 adapter 即可，不需要改 ``tasks.py`` / ``service.py``。

边界（刻意不越界）：
- **不改 ``app/container.py``**（共享文件）。真实 Postgres 装配见 ``app/ingest_runtime.py``。
- **不 import retrieval 模块的实现**。默认分词只是占位，生产必须注入检索侧同一套
  ``tokenize``，否则关键词召回会静默失效。
- **不接真实队列、不连 PG、不建表**。``JobControl`` / ``SourceBytes`` /
  ``GenerationResolver`` 的 Postgres 实现属于后续工作。
"""

from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from pyknora.contracts.common import Ack
from pyknora.contracts.enums import (
    ActorType,
    IngestStage,
    JobStatus,
    ModelConfigStatus,
    ModelType,
)
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1, VersionRef
from pyknora.contracts.models import ModelRuntime
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.devtools.fakes.model_config import FakeModelConfigPort
from pyknora.devtools.fakes.model_provider import FakeModelProviderPort
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.parsing import TextParser
from pyknora.modules.ingestion.tasks import (
    FAIL_TERMINAL,
    TaskDeps,
    TaskOutcome,
    UnitOfWork,
    make_attempt,
)
from pyknora.worker.app import collect_handlers

DEV_DIMENSION = 8
"""装配默认向量维度；取小值只为跑得快，生产由真实模型配置的探测结果决定。"""

DEFAULT_POLICY = ChunkPolicy(chunk_size=400, chunk_overlap=0, strategy="LINES", max_chars=800)
"""装配默认切分参数：每片最多 800 字（重叠 100 字），行数只是安全上限。"""

# 配置指纹里登记的切片口径（与 DEFAULT_POLICY 一致）：字符预算与字符重叠。
DEFAULT_CHUNK_CHARS = DEFAULT_POLICY.max_chars
DEFAULT_CHUNK_OVERLAP_CHARS = DEFAULT_POLICY.max_chars // 8

_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def default_tokenize(text: str) -> list[str]:
    """占位分词：只保证装配能端到端跑通，不是检索侧用的那套分词。

    生产必须注入 retrieval 侧同一套 ``tokenize``；A 按协作红线不能 import
    ``modules/retrieval/keyword.py``，所以这里刻意不复用它。
    """
    tokens = _TOKEN_RE.findall(text)
    return tokens or ([text.strip()] if text.strip() else [])


# ── 本地编排端口的内存实现（生产替换为 Postgres adapter）────────────────────


class MemoryUnitOfWork:
    """``UnitOfWork`` 的内存实现：没有事务，每次给一个哑句柄；记录开过几次「事务」。"""

    def __init__(self) -> None:
        self.transactions = 0

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        yield object()


class InMemoryJobControl:
    """``JobControl`` 内存实现：条件领取、记录阶段与终结，供装配和单测观察。"""

    def __init__(self, *, claimable: bool = True, fail_verdict: str = FAIL_TERMINAL) -> None:
        self.claimable = claimable
        # 失败登记的结论可配置：模拟「排回队列重试」或「判失败」。
        self.fail_verdict = fail_verdict
        self.stages: list[IngestStage] = []
        self.finished: list[tuple[JobStatus, str | None]] = []
        self.failures: list[tuple[str, str, bool]] = []

    async def claim(self, payload: JobPayloadV1, tx: object) -> AttemptRef | None:
        del tx
        return make_attempt(payload) if self.claimable else None

    async def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> None:
        del attempt, tx
        self.stages.append(stage)

    async def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> None:
        del attempt, tx
        self.finished.append((status, reason))

    async def fail(
        self,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        *,
        error_class: str,
        reason: str,
        retryable: bool,
        retry_delay_s: int,
        max_auto_retries: int,
        tx: object,
    ) -> str:
        del payload, attempt, retry_delay_s, max_auto_retries, tx
        self.failures.append((error_class, reason, retryable))
        self.finished.append((JobStatus.FAILED, reason))
        return self.fail_verdict if retryable else FAIL_TERMINAL


class RecordingVersionStatus:
    """``VersionStatusPort`` 的内存实现：只记录被调用的顺序。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, UUID]] = []

    async def mark_parsing(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        del ctx, tx
        self.calls.append(("parsing", ref.version_id))
        return Ack()

    async def mark_queued(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        del ctx, tx
        self.calls.append(("queued", ref.version_id))
        return Ack()

    async def mark_failed(self, ctx: AuthContext, ref: VersionRef, tx: object) -> Ack:
        del ctx, tx
        self.calls.append(("failed", ref.version_id))
        return Ack()


class FixedGenerationResolver:
    """``GenerationResolver`` 内存实现：按工作区稳定推一个代次 ID。

    真实实现应查 C 的 ``index_generations`` 表 / ``GenerationPort``；A 不自己造代次，
    这里只是让装配在无数据库时能给出一个确定的 ID。
    """

    def __init__(self, workspace_id: UUID) -> None:
        self.generation_id = uuid.uuid5(
            uuid.NAMESPACE_URL, f"pyknora/dev-generation/{workspace_id}"
        )

    async def active_generation(self, payload: JobPayloadV1, tx: object) -> UUID:
        del payload, tx
        return self.generation_id


class InMemorySourceBytes:
    """``SourceBytes`` 内存实现：装配时塞入一份原文，按版本 ID 取。"""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def fetch(self, payload: JobPayloadV1, tx: object) -> bytes:
        del payload, tx
        return self.raw


# ── 装配件 ────────────────────────────────────────────────────────────────


@dataclass
class IngestAssembly:
    """一次装配的结果；持有依赖与可观察的 Fake，方便单测断言。"""

    deps: TaskDeps
    index_writer: FakeIndexWritePort
    job_control: InMemoryJobControl
    source_bytes: InMemorySourceBytes
    generation_resolver: FixedGenerationResolver
    model_config: FakeModelConfigPort
    model_config_id: UUID
    version_status: RecordingVersionStatus

    async def run(self, payload: JobPayloadV1, uow: UnitOfWork | None = None) -> TaskOutcome:
        """经 Worker 自动发现拿到处理器，用装配好的依赖跑完一次任务尝试。

        这里刻意走 ``collect_handlers()`` 而不是直接调 ``run_ingest_file``：
        自动发现是真实入口，装配层必须能被它驱动，端到端才算通。
        """
        handlers = collect_handlers()
        handler = handlers.get(payload.job_type.value)
        if handler is None:
            raise LookupError(f"没有注册任务处理器：{payload.job_type.value}")
        return await handler(payload, self.deps, uow or MemoryUnitOfWork())


def build_ingest_deps(
    payload: JobPayloadV1,
    raw: bytes,
    *,
    ctx: AuthContext | None = None,
    policy: ChunkPolicy | None = None,
    tokenize: Any = None,
    parser: Any = None,
    chunker: Any = None,
    model_provider: Any = None,
    index_writer: Any = None,
    job_control: Any = None,
    source_bytes: Any = None,
    generation_resolver: Any = None,
    version_status: Any = None,
    claimable: bool = True,
) -> IngestAssembly:
    """装配零件，返回可直接 ``run()`` 的 ``IngestAssembly``。

    所有零件都可注入覆盖：不传就用确定性 Fake（本地可跑），传了就按注入的来
    （生产换真实 adapter 时无需改本函数）。注入自定义 ``index_writer`` 时，
    调用方自己负责登记有效尝试——装配层不替你改外部对象的门禁状态。
    """
    auth_ctx = ctx or AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.SERVICE,
        actor_id=uuid.uuid4(),
        workspace_id=payload.workspace_id,
    )

    config = FakeModelConfigPort()
    config_id = uuid.uuid5(uuid.NAMESPACE_URL, f"pyknora/dev-embedding/{payload.workspace_id}")
    config.register_config(
        ModelRuntime(
            workspace_id=payload.workspace_id,
            model_config_id=config_id,
            model_type=ModelType.EMBEDDING,
            config_version=1,
            provider="fake",
            endpoint="in-memory://fake",
            model_name="deterministic-embedding",
            api_key=SecretStr("dev-fake-key"),
            timeout_ms=1000,
            embedding_dimension=DEV_DIMENSION,
        ),
        status=ModelConfigStatus.ACTIVE,
    )
    provider = model_provider or FakeModelProviderPort(config, default_dimension=DEV_DIMENSION)

    writer = index_writer or FakeIndexWritePort()
    if index_writer is None:
        # Fake 的失效门禁默认拒绝一切尝试；只有默认装配才替调用方登记有效尝试。
        writer.set_valid_attempt(make_attempt(payload))

    control = job_control or InMemoryJobControl(claimable=claimable)
    bytes_source = source_bytes or InMemorySourceBytes(raw)
    generations = generation_resolver or FixedGenerationResolver(payload.workspace_id)
    status_port = version_status or RecordingVersionStatus()

    deps = TaskDeps(
        ctx=auth_ctx,
        parser=parser or TextParser(),
        chunker=chunker or TextChunker(),
        policy=policy or DEFAULT_POLICY,
        model_provider=provider,
        index_writer=writer,
        job_control=control,
        generation_resolver=generations,
        source_bytes=bytes_source,
        tokenize=tokenize or default_tokenize,
        version_status=status_port,
    )
    return IngestAssembly(
        deps=deps,
        index_writer=writer,
        job_control=control,
        source_bytes=bytes_source,
        generation_resolver=generations,
        model_config=config,
        model_config_id=config_id,
        version_status=status_port,
    )
