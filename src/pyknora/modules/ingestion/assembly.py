"""入库流水线装配入口：把 9 个零件装成 ``TaskDeps``，并提供一次端到端可跑的调用。

用途：
- 本地开发 / 单测：默认全部用 devtools 的确定性 Fake 加本文件内的内存实现，
  不连数据库、不接队列。一条任务条进来就能跑完 领取 → 解析 → 切片 → 嵌入 → 写索引。
- 联调 / 生产：``build_ingest_deps`` 的每个零件都可注入覆盖，调用方把 Fake 换成
  真实 adapter 即可，不需要改 ``tasks.py`` / ``service.py``。

边界（刻意不越界）：
- **不改 ``app/container.py``**（共享文件）。装配入口放在 A 模块内，是否纳入全局
  容器由装配层/组长的 PR 决定。
- **不 import retrieval 模块的实现**。默认分词只是占位，生产必须注入检索侧同一套
  ``tokenize``，否则关键词召回会静默失效。
- **不接真实队列、不连 PG、不建表**。``JobControl`` / ``SourceBytes`` /
  ``GenerationResolver`` 的 Postgres 实现属于后续工作。
- 判定（``VersionJudgePort``）与发布（``PublishPort``）仍留注入位但不调用：
  这两步缺的是归属口径，不是本装配入口的零件。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from pyknora.contracts.enums import (
    ActorType,
    IngestStage,
    JobStatus,
    ModelConfigStatus,
    ModelType,
)
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1
from pyknora.contracts.models import ModelRuntime
from pyknora.contracts.runtime import ExecutionBudget, ExecutionContext
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.devtools.fakes.model_config import FakeModelConfigPort
from pyknora.devtools.fakes.model_provider import FakeModelProviderPort
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.parsing import TextParser
from pyknora.modules.ingestion.tasks import TaskDeps, TaskOutcome, make_attempt
from pyknora.worker.app import collect_handlers

DEV_DIMENSION = 8
"""装配默认向量维度；取小值只为跑得快，生产由真实模型配置的探测结果决定。"""

DEFAULT_POLICY = ChunkPolicy(chunk_size=800, chunk_overlap=100, strategy="LINES")
"""装配默认切分参数；生产应注入登记在配置指纹里的参数。"""

_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def default_tokenize(text: str) -> list[str]:
    """占位分词：只保证装配能端到端跑通，不是检索侧用的那套分词。

    生产必须注入 retrieval 侧同一套 ``tokenize``；A 按协作红线不能 import
    ``modules/retrieval/keyword.py``，所以这里刻意不复用它。
    """
    tokens = _TOKEN_RE.findall(text)
    return tokens or ([text.strip()] if text.strip() else [])


# ── 三个本地编排端口的内存实现（契约里没有对应端口，生产替换为 Postgres adapter）──


class InMemoryJobControl:
    """``JobControl`` 内存实现：条件领取、记录阶段与终结，供装配和单测观察。"""

    def __init__(self, *, claimable: bool = True) -> None:
        self.claimable = claimable
        self.stages: list[IngestStage] = []
        self.finished: list[tuple[JobStatus, str | None]] = []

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


class AuthContextEmbeddingAdapter:
    """把 ``AuthContext`` 包成 ``ExecutionContext`` 后转发给嵌入端口实现。

    契约 ``contracts/models.py:148`` 声明 ``embed_texts`` 首参是 ``AuthContext``，
    但 devtools 的 ``FakeModelProviderPort`` 与真实 ``EmbeddingProvider`` 都读
    ``ctx.auth.workspace_id``（即 ``ExecutionContext``）。在装配层做一次包装，
    既不改共享契约、也不改 provider 和 ``service.py``；models 线统一签名后此适配可删。
    Fake 与真实 provider 都能传进来，只要实现 ``embed_texts(ctx, texts, migration_plan)``。
    只转发 A 侧实际调用的 ``embed_texts``，其余端口方法 A 不使用。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def embed_texts(
        self,
        ctx: AuthContext,
        texts: list[str] | tuple[str, ...],
        migration_plan: Any = None,
    ) -> Any:
        exec_ctx = ExecutionContext(
            auth=ctx,
            run_id=uuid.uuid5(uuid.NAMESPACE_URL, f"pyknora/dev-run/{ctx.workspace_id}"),
            budget=ExecutionBudget(
                deadline_at=datetime.now(UTC) + timedelta(minutes=5),
                remaining_steps=100,
                remaining_tokens=10_000,
                remaining_calls=100,
            ),
            attempt=None,
        )
        return await self._inner.embed_texts(exec_ctx, texts, migration_plan=migration_plan)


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

    async def run(self, payload: JobPayloadV1, tx: object | None = None) -> TaskOutcome:
        """经 Worker 自动发现拿到处理器，用装配好的依赖跑完一次任务尝试。

        这里刻意走 ``collect_handlers()`` 而不是直接调 ``run_ingest_file``：
        自动发现是真实入口，装配层必须能被它驱动，端到端才算通。
        """
        handlers = collect_handlers()
        handler = handlers.get(payload.job_type.value)
        if handler is None:
            raise LookupError(f"没有注册任务处理器：{payload.job_type.value}")
        return await handler(payload, self.deps, object() if tx is None else tx)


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
    claimable: bool = True,
) -> IngestAssembly:
    """装配 9 个零件，返回可直接 ``run()`` 的 ``IngestAssembly``。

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
    provider = model_provider or AuthContextEmbeddingAdapter(
        FakeModelProviderPort(config, default_dimension=DEV_DIMENSION)
    )

    writer = index_writer or FakeIndexWritePort()
    if index_writer is None:
        # Fake 的失效门禁默认拒绝一切尝试；只有默认装配才替调用方登记有效尝试。
        writer.set_valid_attempt(make_attempt(payload))

    control = job_control or InMemoryJobControl(claimable=claimable)
    bytes_source = source_bytes or InMemorySourceBytes(raw)
    generations = generation_resolver or FixedGenerationResolver(payload.workspace_id)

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
    )
    return IngestAssembly(
        deps=deps,
        index_writer=writer,
        job_control=control,
        source_bytes=bytes_source,
        generation_resolver=generations,
        model_config=config,
        model_config_id=config_id,
    )
