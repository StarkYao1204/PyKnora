"""索引期参数重建：按目标切片配置重解析、切片、嵌入并原子切换代次。

流程：
1. 管理员保存索引期参数后发起重建 → 创建候选代次与 ``kind=FULL`` 计划；
2. Worker 逐文档读取原件 → 重新解析/切片 → 目标 Embedding 嵌入 → 写候选索引与
   候选代次切片（旧代次切片保留，旧引用仍可读）；
3. 全部成功后原子激活候选代次、切换 Embedding 配置；失败保留旧代次继续服务。

与并发写入的关系：重建期间知识库照常上传。每轮处理完当前的生效文档后会复核，
切换代次前在锁住生效代次后再确认一次候选代次覆盖了全部生效版本，没覆盖的再补一轮
（有上限）；处理途中被删除或换了生效版本的文档直接跳过，不让整次重建失败。

本模块只依赖 contracts 与检索模块内部实现；解析/切片、嵌入、索引写入、切片存储
与任务状态均通过注入的端口完成。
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

from sqlalchemy import insert, select, text, update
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
from pyknora.contracts.ingestion import ChunkPolicy, ParsedContent, TextChunk, chunk_id_for
from pyknora.contracts.knowledge import AttemptRef, JobPayloadV1, SourceRef, VersionRef
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelConfigPort, ModelProviderPort
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    IndexBuildSettings,
    IndexRebuildPlan,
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

EMBED_BATCH_SIZE = 32
_PERMANENT = "PERMANENT"

# 重建期间知识库可能有新上传：每轮处理完当前的生效文档后再复核，最多补齐这么多轮。
_MAX_CATCH_UP_PASSES = 5
_INTERRUPTED_REASON = "任务执行被中断（超时或进程取消），重建未完成"

# run() 按列读取计划：原生连接上的 ORM 查询不会折叠成实体，取列再 mappings() 才是整行。
_REBUILD_COLUMNS = (
    EmbeddingMigration.plan_id,
    EmbeddingMigration.kb_id,
    EmbeddingMigration.from_config_id,
    EmbeddingMigration.to_config_id,
    EmbeddingMigration.to_generation_id,
    EmbeddingMigration.snapshot_sha256,
    EmbeddingMigration.to_profile,
    EmbeddingMigration.status,
    EmbeddingMigration.job_id,
    EmbeddingMigration.created_at,
)


class VersionChunkBuilderPort(Protocol):
    def build(
        self, ctx: AuthContext, ref: VersionRef, policy: ChunkPolicy
    ) -> Awaitable[tuple[ParsedContent, list[TextChunk]]]: ...


class ChunkWriterPort(Protocol):
    def __call__(
        self,
        tx: object,
        ref: VersionRef,
        chunks: list[TextChunk],
        parsed: ParsedContent,
        generation_id: uuid.UUID,
    ) -> Awaitable[Any]: ...


class RebuildJobControl(Protocol):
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
class RebuildOutcome:
    status: JobStatus
    written: int = 0
    reason: str | None = None


def _connection_for(tx: object) -> AsyncConnection:
    if not isinstance(tx, AsyncConnection):
        raise TypeError("索引重建要求 tx 是 AsyncConnection")
    return tx


def _fingerprint_hash(parts: Sequence[object]) -> str:
    return hashlib.sha256(":".join(str(part) for part in parts).encode()).hexdigest()


class IndexRebuildService:
    def __init__(
        self,
        session_factory: sessionmaker,
        authz: AuthzPort,
        model_config: ModelConfigPort,
        *,
        builder: VersionChunkBuilderPort,
        embedder: ModelProviderPort,
        tokenize: Callable[[str], list[str]],
        writer: IndexWritePort,
        chunk_writer: ChunkWriterPort,
        job_control: RebuildJobControl,
        generation_build: GenerationBuildService,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._model_config = model_config
        self._builder = builder
        self._embedder = embedder
        self._tokenize = tokenize
        self._writer = writer
        self._chunk_writer = chunk_writer
        self._jobs = job_control
        self._generation_build = generation_build

    async def prepare(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        settings: IndexBuildSettings,
        job_id: uuid.UUID,
        tx: object,
    ) -> tuple[JobPayloadV1, IndexRebuildPlan, bool]:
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
            raise invalid_state("知识库还没有生效索引代次：请先上传文档完成首次索引。")
        active_fp = ConfigFingerprint.model_validate(active["config_fingerprint"])
        target_config_id = settings.embedding_config_id or active_fp.embedding_config_id

        if target_config_id != active_fp.embedding_config_id:
            probe_plan = EmbeddingMigrationPlan(
                plan_id=uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"pyknora/rebuild/probe/{ctx.workspace_id}/{kb_id}/{job_id}",
                ),
                workspace_id=ctx.workspace_id,
                from_config_id=active_fp.embedding_config_id,
                to_config_id=target_config_id,
                active_version_snapshot_sha256="0" * 64,
                created_at=datetime.now(UTC),
            )
            try:
                runtime = await self._model_config.get_runtime(
                    ctx.workspace_id, ModelType.EMBEDDING, probe_plan
                )
            except DomainError as exc:
                raise invalid_request(f"目标 Embedding 配置不可用：{exc.message}") from exc
            if runtime.embedding_dimension is None:
                raise invalid_state("目标 Embedding 配置尚未探测出维度，请先探测成功。")

        fingerprint_sha = _fingerprint_hash(
            (
                ctx.workspace_id,
                kb_id,
                settings.chunk_size,
                settings.chunk_overlap,
                settings.max_chars,
                settings.preprocessing_version,
                target_config_id,
            )
        )
        fingerprint = ConfigFingerprint(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            chunk_max_chars=settings.max_chars,
            embedding_config_id=target_config_id,
            preprocessing_version=settings.preprocessing_version,
            fingerprint_sha256=fingerprint_sha,
        )
        if (
            fingerprint.chunk_size == active_fp.chunk_size
            and fingerprint.chunk_overlap == active_fp.chunk_overlap
            and fingerprint.chunk_max_chars == active_fp.chunk_max_chars
            and fingerprint.preprocessing_version == active_fp.preprocessing_version
            and fingerprint.embedding_config_id == active_fp.embedding_config_id
        ):
            raise invalid_state("索引参数与当前生效代次一致，无需重建。")

        latest = (
            (
                await conn.execute(
                    select(
                        EmbeddingMigration.plan_id,
                        EmbeddingMigration.job_id,
                        EmbeddingMigration.to_generation_id,
                        EmbeddingMigration.created_at,
                    )
                    .where(
                        EmbeddingMigration.workspace_id == ctx.workspace_id,
                        EmbeddingMigration.kb_id == kb_id,
                        EmbeddingMigration.kind == "FULL",
                        EmbeddingMigration.status == EmbeddingMigrationStatus.RUNNING,
                    )
                    .order_by(EmbeddingMigration.created_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if latest is not None:
            # 计划挂在 RUNNING 但任务已经结束：这是孤儿计划，关掉它再允许重新发起。
            orphan = await close_orphan_plan(
                conn, latest["plan_id"], latest["job_id"], latest["to_generation_id"]
            )
            if not orphan:
                view = await self._get_view(ctx, latest["plan_id"])
                return self._payload(ctx, latest["plan_id"], latest["job_id"], kb_id), view, True

        generation = await self._generation_build.start_build(ctx, kb_id, fingerprint, tx)
        plan_id = uuid.uuid4()
        now = datetime.now(UTC)
        await conn.execute(
            insert(EmbeddingMigration).values(
                plan_id=plan_id,
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                kind="FULL",
                from_generation_id=active["id"],
                to_generation_id=generation.generation_id,
                from_config_id=active_fp.embedding_config_id,
                to_config_id=target_config_id,
                from_profile=active_fp.model_dump(mode="json"),
                to_profile=fingerprint.model_dump(mode="json"),
                status=EmbeddingMigrationStatus.RUNNING,
                job_id=job_id,
                snapshot_sha256=fingerprint_sha,
                total_documents=0,
                processed_documents=0,
                failed_documents=0,
                error_reason=None,
                created_at=now,
                updated_at=now,
                finished_at=None,
            )
        )
        view = IndexRebuildPlan(
            plan_id=plan_id,
            kb_id=kb_id,
            status="RUNNING",
            progress=0.0,
            total_documents=0,
            processed_documents=0,
            job_id=job_id,
            created_at=now,
        )
        return self._payload(ctx, plan_id, job_id, kb_id), view, False

    async def get(self, ctx: AuthContext, plan_id: uuid.UUID) -> IndexRebuildPlan:
        return await self._get_view(ctx, plan_id)

    async def _get_view(self, ctx: AuthContext, plan_id: uuid.UUID) -> IndexRebuildPlan:
        async with self._session_factory() as db:
            row = (
                (
                    await db.execute(
                        select(EmbeddingMigration).where(
                            EmbeddingMigration.workspace_id == ctx.workspace_id,
                            EmbeddingMigration.plan_id == plan_id,
                            EmbeddingMigration.kind == "FULL",
                        )
                    )
                )
                .scalars()
                .one_or_none()
            )
        if row is None:
            raise not_found("索引重建计划不存在。")
        return self._view_of(row)

    @staticmethod
    def _view_of(row: EmbeddingMigration) -> IndexRebuildPlan:
        total = row.total_documents
        progress = (row.processed_documents / total) if total else 0.0
        return IndexRebuildPlan(
            plan_id=row.plan_id,
            kb_id=row.kb_id,
            status=row.status.value if hasattr(row.status, "value") else str(row.status),
            progress=min(progress, 1.0),
            total_documents=total,
            processed_documents=row.processed_documents,
            job_id=row.job_id,
            error_reason=row.error_reason,
            created_at=row.created_at,
            finished_at=row.finished_at,
        )

    async def run(self, payload: JobPayloadV1) -> RebuildOutcome:
        ctx = self._context_of(payload)
        async with self._session_factory() as db:
            conn = await db.connection()
            # 原生连接上的 select 不会折叠成 ORM 对象：按列取出再用 mappings()，才能拿到整行。
            row = (
                (
                    await conn.execute(
                        select(*_REBUILD_COLUMNS).where(
                            EmbeddingMigration.workspace_id == payload.workspace_id,
                            EmbeddingMigration.plan_id == payload.target_id,
                            EmbeddingMigration.kind == "FULL",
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
                await self._cancel_queued(conn, payload, "重建计划已失效或已结束，未执行")
                await db.commit()
                return RebuildOutcome(status=JobStatus.CANCELLED, reason="重建计划已失效或已结束")
            attempt = await self._jobs.claim(payload, conn)
            await db.commit()
        if attempt is None:
            return RebuildOutcome(
                status=JobStatus.CANCELLED, reason="重建任务已被领取或尝试号已过期"
            )

        fingerprint = ConfigFingerprint.model_validate(row["to_profile"])
        policy = ChunkPolicy(
            chunk_size=fingerprint.chunk_size,
            chunk_overlap=fingerprint.chunk_overlap,
            strategy="LINES",
            max_chars=fingerprint.chunk_max_chars or 0,
        )
        plan = EmbeddingMigrationPlan(
            plan_id=row["plan_id"],
            workspace_id=payload.workspace_id,
            from_config_id=row["from_config_id"],
            to_config_id=row["to_config_id"],
            active_version_snapshot_sha256=row["snapshot_sha256"],
            created_at=_aware(row["created_at"]),
        )
        written = 0
        # 已写进候选代次的文档 → 当时的生效版本。重建期间知识库可能有新上传：每轮处理完
        # 当前的生效文档后再复核，切换代次前确认候选代次覆盖了全部生效版本。
        processed: dict[uuid.UUID, uuid.UUID] = {}
        try:
            for _pass in range(_MAX_CATCH_UP_PASSES):
                current = await self._active_documents(payload.workspace_id, payload.kb_id)
                pending = [
                    (document_id, version_id)
                    for document_id, version_id in current
                    if processed.get(document_id) != version_id
                ]
                if not pending:
                    uncovered = await self._activate(ctx, payload, attempt, row, processed)
                    if uncovered is None:
                        return RebuildOutcome(status=JobStatus.SUCCEEDED, written=written)
                    # 加锁复核时发现有文档刚写进旧代次：它们现在算待处理，再补一轮。
                    pending = uncovered
                    current = uncovered + [
                        item for item in current if processed.get(item[0]) == item[1]
                    ]
                await self._progress(
                    row["plan_id"],
                    total=len(current),
                    processed=len(current) - len(pending),
                    failed=0,
                )
                for done, (document_id, version_id) in enumerate(pending, start=1):
                    ref = VersionRef(
                        workspace_id=payload.workspace_id,
                        kb_id=payload.kb_id,
                        document_id=document_id,
                        version_id=version_id,
                    )
                    try:
                        written += await self._rebuild_document(
                            ctx, payload, attempt, row, ref, policy, plan
                        )
                    except DomainError:
                        # 处理途中文档被删除或换了生效版本：这一份不再需要，跳过而不是让整次重建失败。
                        if await self._is_superseded(payload, document_id, version_id):
                            logger.info(
                                "重建期间文档已删除或更新，跳过：document_id=%s", document_id
                            )
                            continue
                        raise
                    processed[document_id] = version_id
                    await self._progress(
                        row["plan_id"],
                        total=len(current),
                        processed=len(current) - len(pending) + done,
                        failed=0,
                    )
            raise invalid_state("重建期间知识库持续有新文档入库，请在上传结束后重新发起。")
        except asyncio.CancelledError:
            # 协程被取消（超时、进程级中断）：先把计划与候选代次收敛为失败，再原样抛出。
            await self._mark_failed(ctx, payload, attempt, row, _INTERRUPTED_REASON)
            raise
        except Exception as exc:  # noqa: BLE001 - 任务边界：失败收敛为计划与任务状态
            reason = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "index_rebuild_failed", extra={"plan_id": str(row["plan_id"])}, exc_info=True
            )
            await self._mark_failed(ctx, payload, attempt, row, reason)
            return RebuildOutcome(status=JobStatus.FAILED, reason=reason)

    async def _rebuild_document(
        self,
        ctx: AuthContext,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        row: dict,
        ref: VersionRef,
        policy: ChunkPolicy,
        plan: EmbeddingMigrationPlan,
    ) -> int:
        """重解析、切片、嵌入并写入一个文档版本；返回写入的索引条数。

        解析（含识别）与嵌入都是事务外的慢活：期间定时回写任务心跳，巡检才不会把慢任务当成卡死。
        """
        heartbeat = self._heartbeat(payload, attempt)
        parsed, chunks = await run_with_heartbeat(
            lambda: self._builder.build(ctx, ref, policy), heartbeat
        )
        entries = await run_with_heartbeat(
            lambda: self._entries(ctx, ref, chunks, row["to_generation_id"], plan), heartbeat
        )
        per_version = AttemptRef(
            workspace_id=payload.workspace_id,
            job_id=payload.job_id,
            attempt_id=attempt.attempt_id,
            attempt_no=attempt.attempt_no,
            target_id=ref.version_id,
        )
        written = 0
        async with self._session_factory() as db:
            conn = await db.connection()
            if entries:
                written = await self._writer.upsert_pending(
                    per_version, row["to_generation_id"], entries, conn
                )
            await self._chunk_writer(conn, ref, chunks, parsed, row["to_generation_id"])
            await self._jobs.stage(attempt, IngestStage.EMBED, conn)
            await db.commit()
        return written

    def _heartbeat(
        self, payload: JobPayloadV1, attempt: AttemptRef
    ) -> Callable[[], Awaitable[None]]:
        async def beat() -> None:
            async with self._session_factory() as db:
                conn = await db.connection()
                await self._jobs.stage(attempt, IngestStage.EMBED, conn)
                await db.commit()

        return beat

    async def _active_documents(
        self, workspace_id: uuid.UUID, kb_id: uuid.UUID
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """知识库当前全部「未删除且有生效版本」的文档，按创建时间升序。"""
        async with self._session_factory() as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT document_id, active_version_id FROM documents "
                        "WHERE workspace_id = :ws AND kb_id = :kb "
                        "AND deleted_at IS NULL AND active_version_id IS NOT NULL "
                        "ORDER BY created_at"
                    ),
                    {"ws": workspace_id, "kb": kb_id},
                )
            ).all()
        return [(row[0], row[1]) for row in rows]

    async def _is_superseded(
        self, payload: JobPayloadV1, document_id: uuid.UUID, version_id: uuid.UUID
    ) -> bool:
        """文档是否已被删除、或生效版本已不是重建时读到的那个。"""
        async with self._session_factory() as db:
            current = await db.scalar(
                text(
                    "SELECT active_version_id FROM documents "
                    "WHERE workspace_id = :ws AND kb_id = :kb AND document_id = :doc "
                    "AND deleted_at IS NULL"
                ),
                {"ws": payload.workspace_id, "kb": payload.kb_id, "doc": document_id},
            )
        return current is None or current != version_id

    async def _cancel_queued(
        self, conn: AsyncConnection, payload: JobPayloadV1, reason: str
    ) -> None:
        cancel = getattr(self._jobs, "cancel_queued", None)
        if cancel is not None:
            await cancel(payload, reason, conn)

    async def _entries(
        self,
        ctx: AuthContext,
        ref: VersionRef,
        chunks: list[TextChunk],
        generation_id: uuid.UUID,
        plan: EmbeddingMigrationPlan,
    ) -> list[SearchEntry]:
        entries: list[SearchEntry] = []
        for start in range(0, len(chunks), EMBED_BATCH_SIZE):
            batch_chunks = chunks[start : start + EMBED_BATCH_SIZE]
            batch = await self._embedder.embed_texts(
                ctx, [chunk.text for chunk in batch_chunks], plan
            )
            if len(batch.vectors) != len(batch_chunks):
                raise ValueError("嵌入返回数量与切片数量不一致")
            for chunk, vector in zip(batch_chunks, batch.vectors, strict=True):
                entries.append(
                    SearchEntry(
                        ref=SourceRef(
                            **ref.model_dump(),
                            chunk_id=chunk_id_for(generation_id, ref.version_id, chunk.chunk_no),
                        ),
                        embedding_config_id=batch.model_config_id,
                        dimension=batch.dimension,
                        embedding=vector,
                        keyword_tokens=self._tokenize(chunk.text),
                    )
                )
        return entries

    async def _activate(
        self,
        ctx: AuthContext,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        row: dict,
        processed: dict[uuid.UUID, uuid.UUID],
    ) -> list[tuple[uuid.UUID, uuid.UUID]] | None:
        """原子激活候选代次并切换 Embedding 配置；旧代次退役但切片保留。

        切换前先锁住当前生效代次并复核：正在提交的入库事务对这一行持有共享锁，等它们提交后
        再读生效版本集合，看到的才是完整的。此时若还有生效版本不在候选代次里（重建期间
        刚入库的文档），不切换，把这些文档返回给调用方再补一轮——否则它们切换后检索不到。
        """
        now = datetime.now(UTC)
        async with self._session_factory() as db:
            conn = await db.connection()
            locked = (
                (
                    await conn.execute(
                        select(IndexGeneration.id)
                        .where(
                            IndexGeneration.workspace_id == payload.workspace_id,
                            IndexGeneration.kb_id == row["kb_id"],
                            IndexGeneration.status == GenerationStatus.ACTIVE,
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .one_or_none()
            )
            if locked is None:
                raise invalid_state("知识库没有可切换的生效索引代次。")
            uncovered = [
                (document_id, version_id)
                for document_id, version_id in await self._active_documents(
                    payload.workspace_id, row["kb_id"]
                )
                if processed.get(document_id) != version_id
            ]
            if uncovered:
                return uncovered  # 不提交：会话关闭即回滚，释放代次行锁

            await conn.execute(
                update(IndexGeneration)
                .where(
                    IndexGeneration.workspace_id == payload.workspace_id,
                    IndexGeneration.kb_id == row["kb_id"],
                    IndexGeneration.status == GenerationStatus.ACTIVE,
                    IndexGeneration.id != row["to_generation_id"],
                )
                .values(status=GenerationStatus.RETIRED)
            )
            await conn.execute(
                update(IndexGeneration)
                .where(IndexGeneration.id == row["to_generation_id"])
                .values(status=GenerationStatus.ACTIVE, activated_at=now)
            )
            if row["to_config_id"] != row["from_config_id"]:
                await self._model_config.switch_active(
                    payload.workspace_id, ModelType.EMBEDDING, row["to_config_id"], conn
                )
            await conn.execute(
                update(EmbeddingMigration)
                .where(EmbeddingMigration.plan_id == row["plan_id"])
                .values(
                    status=EmbeddingMigrationStatus.READY,
                    error_reason=None,
                    finished_at=now,
                    updated_at=now,
                )
            )
            await self._jobs.finish(attempt, JobStatus.SUCCEEDED, None, conn)
            await db.commit()
            return None

    async def _mark_failed(
        self,
        ctx: AuthContext,
        payload: JobPayloadV1,
        attempt: AttemptRef,
        row: dict,
        reason: str,
    ) -> None:
        try:
            async with self._session_factory() as db:
                conn = await db.connection()
                await conn.execute(
                    update(IndexGeneration)
                    .where(
                        IndexGeneration.id == row["to_generation_id"],
                        IndexGeneration.status == GenerationStatus.BUILDING,
                    )
                    .values(status=GenerationStatus.FAILED)
                )
                await conn.execute(
                    update(EmbeddingMigration)
                    .where(EmbeddingMigration.plan_id == row["plan_id"])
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
        except Exception:  # noqa: BLE001 - 失败标记是旁路
            logger.warning("index_rebuild_fail_mark_failed", exc_info=True)

    async def _progress(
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

    def _context_of(self, payload: JobPayloadV1) -> AuthContext:
        return AuthContext(
            request_id=payload.request_id,
            actor_type=payload.actor_type,
            actor_id=payload.actor_id,
            workspace_id=payload.workspace_id,
        )

    @staticmethod
    def _payload(
        ctx: AuthContext, plan_id: uuid.UUID, job_id: uuid.UUID, kb_id: uuid.UUID
    ) -> JobPayloadV1:
        return JobPayloadV1(
            job_type=JobType.REBUILD_INDEX,
            workspace_id=ctx.workspace_id,
            job_id=job_id,
            request_id=ctx.request_id,
            actor_id=ctx.actor_id,
            actor_type=ctx.actor_type,
            expected_attempt_no=1,
            target_id=plan_id,
            kb_id=kb_id,
        )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


__all__ = ["IndexRebuildService", "RebuildOutcome"]
