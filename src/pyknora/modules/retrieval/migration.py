"""换 Embedding 配置的索引迁移：规划、后台重建与进度（D8）。

职责边界：
- 只依赖 ``contracts`` 与检索模块内部实现；切片正文读取、嵌入、索引写入与任务
  状态都通过注入的端口完成，装配见 ``app/migration_runtime.py``。
- 重建按「文档版本」分批：外部嵌入在事务外，写入与进度在同一短事务；
  ``upsert_entries`` 的冲突更新保证补跑幂等。
- 迁移失败不自动重试（重嵌入代价高、半成品可复用），由管理员重新发起。

状态机：``RUNNING`` → ``READY``（重建完成，待校验 / 激活）或 ``FAILED``。
同一目标配置再次发起：RUNNING 幂等返回原计划，READY 复用候选代次补跑，
FAILED 新建候选代次与计划；任务已结束却仍挂在 RUNNING 的孤儿计划会被自动关闭。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import (
    ActorType,
    EmbeddingMigrationStatus,
    GenerationStatus,
    GrantLevel,
    IngestStage,
    JobStatus,
    JobType,
    ModelType,
)
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1
from pyknora.contracts.models import (
    EmbeddingMigrationPlan,
    ModelConfigPort,
    ModelProviderPort,
)
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    EmbeddingMigrationView,
    GenerationRef,
    IndexWritePort,
    SearchEntry,
)
from pyknora.modules.retrieval.generation_build import (
    GenerationBuildService,
    close_orphan_plan,
)
from pyknora.modules.retrieval.models import EmbeddingMigration, IndexGeneration
from pyknora.shared.heartbeat import run_with_heartbeat
from pyknora.shared.web.errors import forbidden, invalid_request, invalid_state, not_found

logger = logging.getLogger(__name__)

# 每次外部嵌入的切片数；过大容易撞上游请求上限，过小则往返过多。
EMBED_BATCH_SIZE = 32
# 迁移失败按确定性处理：人工重新发起，不在后台空转。
_PERMANENT = "PERMANENT"
# 迁移期间知识库可能有新上传：每轮处理完当前生效的切片后再复核，最多补齐这么多轮。
_MAX_CATCH_UP_PASSES = 5
_INTERRUPTED_REASON = "任务执行被中断（超时或进程取消），迁移未完成"


class MigrationChunkLike(Protocol):
    """切片读取端口的最小形状（ingestion 的 ActiveChunk 直接满足）。"""

    ref: Any
    text: str


class MigrationJobControl(Protocol):
    """迁移任务状态写入口；实现同入库的 PostgresJobControl。"""

    def claim(self, payload: JobPayloadV1, tx: object) -> Awaitable[AttemptRef | None]: ...

    def cancel_queued(self, payload: JobPayloadV1, reason: str, tx: object) -> Awaitable[bool]: ...

    def stage(self, attempt: AttemptRef, stage: IngestStage, tx: object) -> Awaitable[None]: ...

    def finish(
        self, attempt: AttemptRef, status: JobStatus, reason: str | None, tx: object
    ) -> Awaitable[None]: ...

    def fail(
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
    ) -> Awaitable[str]: ...


@dataclass(frozen=True)
class MigrationOutcome:
    status: JobStatus
    written: int = 0
    reason: str | None = None


_MIGRATION_COLUMNS = (
    EmbeddingMigration.plan_id,
    EmbeddingMigration.kb_id,
    EmbeddingMigration.from_generation_id,
    EmbeddingMigration.to_generation_id,
    EmbeddingMigration.from_config_id,
    EmbeddingMigration.to_config_id,
    EmbeddingMigration.status,
    EmbeddingMigration.job_id,
    EmbeddingMigration.snapshot_sha256,
    EmbeddingMigration.total_documents,
    EmbeddingMigration.processed_documents,
    EmbeddingMigration.failed_documents,
    EmbeddingMigration.error_reason,
    EmbeddingMigration.created_at,
    EmbeddingMigration.finished_at,
)


def _connection_for(tx: object) -> AsyncConnection:
    if not isinstance(tx, AsyncConnection):
        raise TypeError("索引迁移要求 tx 是 AsyncConnection")
    return tx


def _view_of(row: Any) -> EmbeddingMigrationView:
    data = {name: row[name] for name in EmbeddingMigrationView.model_fields}
    return EmbeddingMigrationView.model_validate(data)


class EmbeddingMigrationService:
    def __init__(
        self,
        session_factory: sessionmaker,
        authz: AuthzPort,
        model_config: ModelConfigPort,
        *,
        chunk_lister: Callable[[uuid.UUID, uuid.UUID], Awaitable[Sequence[MigrationChunkLike]]],
        embedder: ModelProviderPort,
        tokenize: Callable[[str], list[str]],
        writer: IndexWritePort,
        job_control: MigrationJobControl,
        generation_build: GenerationBuildService,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._model_config = model_config
        self._chunk_lister = chunk_lister
        self._embedder = embedder
        self._tokenize = tokenize
        self._writer = writer
        self._jobs = job_control
        self._builder = generation_build

    # ── 规划 ────────────────────────────────────────────────────────────

    async def prepare(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        to_config_id: uuid.UUID,
        job_id: uuid.UUID,
        tx: object,
    ) -> tuple[JobPayloadV1, EmbeddingMigrationView, bool]:
        """校验目标配置并登记候选代次与迁移计划；返回（载荷, 视图, 是否复用）。

        ``tx`` 由调用方提供并负责提交；任务行与计划行在同一事务里落库。
        """
        await self._require_manage(ctx, kb_id, tx)
        conn = _connection_for(tx)
        active = (
            (
                await conn.execute(
                    select(IndexGeneration.id, IndexGeneration.config_fingerprint)
                    .where(
                        IndexGeneration.workspace_id == ctx.workspace_id,
                        IndexGeneration.kb_id == kb_id,
                        IndexGeneration.status == GenerationStatus.ACTIVE,
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if active is None:
            raise invalid_state("知识库需要先初始化生效索引代次。")
        active_id = active["id"]
        active_fp = ConfigFingerprint.model_validate(active["config_fingerprint"])
        if active_fp.embedding_config_id == to_config_id:
            raise invalid_state("目标 Embedding 配置与当前生效配置相同。")

        snapshot_sha = hashlib.sha256(
            f"migrate:{ctx.workspace_id}:{kb_id}:{active_id}:{to_config_id}".encode()
        ).hexdigest()
        probe_plan = EmbeddingMigrationPlan(
            plan_id=uuid.uuid5(
                uuid.NAMESPACE_URL, f"pyknora/migrate/probe/{ctx.workspace_id}/{kb_id}/{job_id}"
            ),
            workspace_id=ctx.workspace_id,
            from_config_id=active_fp.embedding_config_id,
            to_config_id=to_config_id,
            active_version_snapshot_sha256=snapshot_sha,
            created_at=datetime.now(UTC),
        )
        try:
            runtime = await self._model_config.get_runtime(
                ctx.workspace_id, ModelType.EMBEDDING, probe_plan
            )
        except DomainError as exc:
            raise invalid_request(f"目标 Embedding 配置不可用：{exc.message}") from exc
        if runtime.model_config_id != to_config_id:
            raise invalid_request("目标 Embedding 配置不可用。")
        if runtime.embedding_dimension is None:
            raise invalid_state("目标 Embedding 配置尚未探测出维度，请先探测成功。")

        # 同一目标配置的重复发起：RUNNING 幂等返回；READY 复用候选代次补跑。
        latest = (
            (
                await conn.execute(
                    select(*_MIGRATION_COLUMNS)
                    .where(
                        EmbeddingMigration.workspace_id == ctx.workspace_id,
                        EmbeddingMigration.kb_id == kb_id,
                        EmbeddingMigration.to_config_id == to_config_id,
                    )
                    .order_by(EmbeddingMigration.created_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if latest is not None:
            if latest["status"] is EmbeddingMigrationStatus.RUNNING:
                # 计划挂在 RUNNING 但任务已经结束：孤儿计划，关掉它再允许新建。
                orphan = await close_orphan_plan(
                    conn, latest["plan_id"], latest["job_id"], latest["to_generation_id"]
                )
                if not orphan:
                    payload = self._payload(ctx, latest["plan_id"], latest["job_id"], kb_id)
                    return payload, _view_of(latest), True
            if latest["status"] is EmbeddingMigrationStatus.READY:
                plan_id = latest["plan_id"]
                await conn.execute(
                    update(EmbeddingMigration)
                    .where(EmbeddingMigration.plan_id == plan_id)
                    .values(
                        status=EmbeddingMigrationStatus.RUNNING,
                        job_id=job_id,
                        total_documents=0,
                        processed_documents=0,
                        failed_documents=0,
                        error_reason=None,
                        finished_at=None,
                        updated_at=datetime.now(UTC),
                    )
                )
                view = EmbeddingMigrationView(
                    plan_id=plan_id,
                    kb_id=kb_id,
                    from_generation_id=latest["from_generation_id"],
                    to_generation_id=latest["to_generation_id"],
                    from_config_id=latest["from_config_id"],
                    to_config_id=latest["to_config_id"],
                    status=EmbeddingMigrationStatus.RUNNING,
                    job_id=job_id,
                    total_documents=0,
                    processed_documents=0,
                    failed_documents=0,
                    error_reason=None,
                    created_at=latest["created_at"],
                    finished_at=None,
                )
                return self._payload(ctx, plan_id, job_id, kb_id), view, False

        # 新建候选代次与计划；FAILED 的历史计划保留作审计。
        fingerprint = active_fp.model_copy(
            update={"embedding_config_id": to_config_id, "fingerprint_sha256": snapshot_sha}
        )
        generation = await self._builder.start_build(ctx, kb_id, fingerprint, tx)
        plan_id = uuid.uuid4()
        now = datetime.now(UTC)
        await conn.execute(
            insert(EmbeddingMigration).values(
                plan_id=plan_id,
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                from_generation_id=active_id,
                to_generation_id=generation.generation_id,
                from_config_id=active_fp.embedding_config_id,
                to_config_id=to_config_id,
                status=EmbeddingMigrationStatus.RUNNING,
                job_id=job_id,
                snapshot_sha256=snapshot_sha,
                total_documents=0,
                processed_documents=0,
                failed_documents=0,
                error_reason=None,
                created_at=now,
                updated_at=now,
                finished_at=None,
            )
        )
        view = EmbeddingMigrationView(
            plan_id=plan_id,
            kb_id=kb_id,
            from_generation_id=active_id,
            to_generation_id=generation.generation_id,
            from_config_id=active_fp.embedding_config_id,
            to_config_id=to_config_id,
            status=EmbeddingMigrationStatus.RUNNING,
            job_id=job_id,
            total_documents=0,
            processed_documents=0,
            failed_documents=0,
            created_at=now,
        )
        return self._payload(ctx, plan_id, job_id, kb_id), view, False

    async def get(self, ctx: AuthContext, plan_id: uuid.UUID) -> EmbeddingMigrationView:
        async with self._session_factory() as db:
            row = (
                (
                    await db.execute(
                        select(*_MIGRATION_COLUMNS).where(
                            EmbeddingMigration.workspace_id == ctx.workspace_id,
                            EmbeddingMigration.plan_id == plan_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise not_found("索引迁移计划不存在。")
        return _view_of(row)

    # ── 执行 ────────────────────────────────────────────────────────────

    def context_of(self, payload: JobPayloadV1) -> AuthContext:
        return AuthContext(
            request_id=payload.request_id,
            actor_type=payload.actor_type,
            actor_id=payload.actor_id,
            workspace_id=payload.workspace_id,
        )

    async def run(self, payload: JobPayloadV1) -> MigrationOutcome:
        ctx = self.context_of(payload)
        async with self._session_factory() as db:
            conn = await db.connection()
            row = (
                (
                    await conn.execute(
                        select(*_MIGRATION_COLUMNS).where(
                            EmbeddingMigration.workspace_id == payload.workspace_id,
                            EmbeddingMigration.plan_id == payload.target_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if (
                row is None
                or row["status"] is not EmbeddingMigrationStatus.RUNNING
                or row["job_id"] != payload.job_id
                or payload.kb_id is None
            ):
                # 计划已结束或换了任务号：把仍在排队的任务收掉，否则巡检会无限补投。
                await self._cancel_queued(conn, payload, "迁移计划已失效或已结束，未执行")
                await db.commit()
                return MigrationOutcome(
                    status=JobStatus.CANCELLED, reason="迁移计划已失效或已结束，跳过"
                )
            attempt = await self._jobs.claim(payload, conn)
            await db.commit()
        if attempt is None:
            return MigrationOutcome(
                status=JobStatus.CANCELLED, reason="迁移任务已被领取或尝试号已过期，跳过"
            )

        created_at = row["created_at"]
        if created_at.tzinfo is None:
            # SQLite 读回的是不带时区的 UTC；契约要求带时区。
            created_at = created_at.replace(tzinfo=UTC)
        plan = EmbeddingMigrationPlan(
            plan_id=row["plan_id"],
            workspace_id=payload.workspace_id,
            from_config_id=row["from_config_id"],
            to_config_id=row["to_config_id"],
            active_version_snapshot_sha256=row["snapshot_sha256"],
            created_at=created_at,
        )
        generation = GenerationRef(
            workspace_id=payload.workspace_id,
            kb_id=row["kb_id"],
            generation_id=row["to_generation_id"],
        )
        written = 0
        # 已重嵌入的版本与文档。迁移期间知识库可能有新上传：每轮处理完当前生效的切片后再复核，
        # 没覆盖到的再补一轮（有上限），减少「迁移期间新上传的文档不在候选代次里」的情况。
        done: set[uuid.UUID] = set()
        seen_documents: set[uuid.UUID] = set()
        try:
            for _pass in range(_MAX_CATCH_UP_PASSES):
                documents = await self._pending_versions(payload, generation, done)
                if not documents:
                    break
                seen_documents.update(documents)
                for document_id, versions in documents.items():
                    for version_id, version_chunks in versions.items():
                        heartbeat = self._heartbeat(payload, attempt)
                        entries = await run_with_heartbeat(
                            lambda: self._entries(ctx, version_id, version_chunks, plan),
                            heartbeat,
                        )
                        if entries:
                            per_version = AttemptRef(
                                workspace_id=payload.workspace_id,
                                job_id=payload.job_id,
                                attempt_id=attempt.attempt_id,
                                attempt_no=attempt.attempt_no,
                                target_id=version_id,
                            )
                            async with self._session_factory() as db:
                                conn = await db.connection()
                                written += await self._writer.upsert_pending(
                                    per_version, generation.generation_id, entries, conn, plan
                                )
                                await self._jobs.stage(attempt, IngestStage.EMBED, conn)
                                await db.commit()
                        done.add(version_id)
                    await self._update_progress(
                        row["plan_id"],
                        total=len(seen_documents),
                        processed=len(seen_documents)
                        - sum(
                            1
                            for pending_id, pending_versions in documents.items()
                            if any(version not in done for version in pending_versions)
                        ),
                        failed=0,
                    )
            else:
                raise invalid_state("迁移期间知识库持续有新文档入库，请在上传结束后重新发起。")

            async with self._session_factory() as db:
                conn = await db.connection()
                await self._jobs.finish(attempt, JobStatus.SUCCEEDED, None, conn)
                await conn.execute(
                    update(EmbeddingMigration)
                    .where(EmbeddingMigration.plan_id == row["plan_id"])
                    .values(
                        status=EmbeddingMigrationStatus.READY,
                        total_documents=len(seen_documents),
                        processed_documents=len(seen_documents),
                        error_reason=None,
                        finished_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                await db.commit()
            return MigrationOutcome(status=JobStatus.SUCCEEDED, written=written)
        except asyncio.CancelledError:
            # 协程被取消（超时、进程级中断）：先把计划与候选代次收敛为失败，再原样抛出。
            await self._mark_failed(
                ctx, payload, attempt, generation, row["plan_id"], _INTERRUPTED_REASON
            )
            raise
        except Exception as exc:  # noqa: BLE001 - 任务边界：失败收敛为计划与任务状态
            reason = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "embedding_migration_failed", extra={"plan_id": str(row["plan_id"])}, exc_info=True
            )
            await self._mark_failed(ctx, payload, attempt, generation, row["plan_id"], reason)
            return MigrationOutcome(status=JobStatus.FAILED, reason=reason)

    async def _pending_versions(
        self,
        payload: JobPayloadV1,
        generation: GenerationRef,
        done: set[uuid.UUID],
    ) -> dict[uuid.UUID, dict[uuid.UUID, list[MigrationChunkLike]]]:
        """当前生效切片里还没重嵌入的版本，按文档、版本分组；全部处理完时为空。"""
        chunks = await self._chunk_lister(payload.workspace_id, generation.kb_id)
        documents: dict[uuid.UUID, dict[uuid.UUID, list[MigrationChunkLike]]] = {}
        for chunk in chunks:
            ref = chunk.ref
            if ref.version_id in done:
                continue
            documents.setdefault(ref.document_id, {}).setdefault(ref.version_id, []).append(chunk)
        return documents

    def _heartbeat(
        self, payload: JobPayloadV1, attempt: AttemptRef
    ) -> Callable[[], Awaitable[None]]:
        async def beat() -> None:
            # 整个版本的嵌入可能连续几分钟不出进度：定时回写心跳，巡检才不会把慢任务当成卡死。
            async with self._session_factory() as db:
                conn = await db.connection()
                await self._jobs.stage(attempt, IngestStage.EMBED, conn)
                await db.commit()

        return beat

    async def _cancel_queued(
        self, conn: AsyncConnection, payload: JobPayloadV1, reason: str
    ) -> None:
        cancel = getattr(self._jobs, "cancel_queued", None)
        if cancel is not None:
            await cancel(payload, reason, conn)

    async def _entries(
        self,
        ctx: AuthContext,
        version_id: uuid.UUID,
        chunks: Sequence[MigrationChunkLike],
        plan: EmbeddingMigrationPlan,
    ) -> list[SearchEntry]:
        entries: list[SearchEntry] = []
        for start in range(0, len(chunks), EMBED_BATCH_SIZE):
            batch_chunks = chunks[start : start + EMBED_BATCH_SIZE]
            texts = [chunk.text for chunk in batch_chunks]
            batch = await self._embedder.embed_texts(ctx, texts, plan)
            if len(batch.vectors) != len(batch_chunks):
                raise ValueError("嵌入返回数量与切片数量不一致")
            for chunk, vector in zip(batch_chunks, batch.vectors, strict=True):
                entries.append(
                    SearchEntry(
                        ref=chunk.ref,
                        embedding_config_id=batch.model_config_id,
                        dimension=batch.dimension,
                        embedding=vector,
                        keyword_tokens=self._tokenize(chunk.text),
                    )
                )
        return entries

    async def _mark_failed(
        self,
        ctx: AuthContext,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        generation: GenerationRef,
        plan_id: uuid.UUID,
        reason: str,
    ) -> None:
        # 候选代次置 FAILED；管理员下次发起会新建代次。
        try:
            async with self._session_factory() as db:
                conn = await db.connection()
                await self._builder.fail_build(ctx, generation, conn)
                await db.commit()
        except Exception:  # noqa: BLE001 - 失败标记是旁路，任务状态必须落库
            logger.warning("embedding_migration_fail_build_failed", exc_info=True)
        async with self._session_factory() as db:
            conn = await db.connection()
            await conn.execute(
                update(EmbeddingMigration)
                .where(EmbeddingMigration.plan_id == plan_id)
                .values(
                    status=EmbeddingMigrationStatus.FAILED,
                    error_reason=reason[:2000],
                    finished_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            )
            await self._jobs.fail(
                payload,
                attempt,
                error_class=_PERMANENT,
                reason=reason,
                retryable=False,
                retry_delay_s=0,
                max_auto_retries=0,
                tx=conn,
            )
            await db.commit()

    async def _update_progress(
        self, plan_id: uuid.UUID, *, total: int, processed: int, failed: int
    ) -> None:
        async with self._session_factory() as db:
            conn = await db.connection()
            await conn.execute(
                update(EmbeddingMigration)
                .where(EmbeddingMigration.plan_id == plan_id)
                .values(
                    total_documents=total,
                    processed_documents=processed,
                    failed_documents=failed,
                    updated_at=datetime.now(UTC),
                )
            )
            await db.commit()

    async def _require_manage(self, ctx: AuthContext, kb_id: uuid.UUID, tx: object) -> None:
        if ctx.actor_type is not ActorType.USER:
            raise forbidden()
        await self._authz.recheck_actor(
            ctx.workspace_id, ctx.actor_id, [kb_id], GrantLevel.MANAGE, tx
        )

    @staticmethod
    def _payload(
        ctx: AuthContext, plan_id: uuid.UUID, job_id: uuid.UUID, kb_id: uuid.UUID
    ) -> JobPayloadV1:
        return JobPayloadV1(
            job_type=JobType.MIGRATE_EMBEDDING,
            workspace_id=ctx.workspace_id,
            job_id=job_id,
            request_id=ctx.request_id,
            actor_id=ctx.actor_id,
            actor_type=ctx.actor_type,
            expected_attempt_no=1,
            target_id=plan_id,
            kb_id=kb_id,
        )
