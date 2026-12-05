"""构建独立的索引代次，候选代次构建期间保持线上代次生效。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import String, Uuid, column, insert, select, table, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.enums import (
    ActorType,
    EmbeddingMigrationStatus,
    GenerationStatus,
    GrantLevel,
)
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import AttemptRef
from pyknora.contracts.models import EmbeddingMigrationPlan
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    GenerationRef,
    GenerationView,
    IndexWritePort,
    SearchEntry,
)
from pyknora.modules.retrieval.models import (
    GENERATION_VIEW_COLUMNS,
    EmbeddingMigration,
    IndexGeneration,
)
from pyknora.shared.web.errors import forbidden, invalid_request, invalid_state, not_found

_LOG = logging.getLogger(__name__)

# 任务表归入库模块：这里只用轻量表定义读任务状态，不跨模块 import ORM。
_INGEST_JOBS = table("ingest_jobs", column("job_id", Uuid), column("status", String))

# 任务已到终态（或任务行根本不存在），计划却还挂在 RUNNING：不会再有 Worker 推进它。
_CLOSED_JOB_STATUSES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_ORPHAN_REASON = "任务已结束但计划未收尾，已自动关闭；请重新发起"


async def close_orphan_plan(
    conn: AsyncConnection, plan_id: UUID, job_id: UUID, to_generation_id: UUID
) -> bool:
    """RUNNING 计划的任务其实已经结束（例如执行中反复被杀）：关掉计划与候选代次。

    不关掉的话，同一目标再次发起只会原样返回这个永远不会推进的计划。

    Returns:
        True 表示已关闭，调用方可以继续新建计划；False 表示任务仍在执行，应当复用。
    """
    job_status = None
    try:
        async with conn.begin_nested():
            job_status = (
                await conn.execute(
                    select(_INGEST_JOBS.c.status).where(_INGEST_JOBS.c.job_id == job_id)
                )
            ).scalar_one_or_none()
    except DBAPIError as exc:
        # 读不到任务状态（例如局部测试库没有任务表）时按「任务仍在执行」处理，不关计划。
        _LOG.debug("读取任务状态失败，按运行中处理", exc_info=exc)
        return False
    if job_status is not None and job_status not in _CLOSED_JOB_STATUSES:
        return False
    now = datetime.now(UTC)
    await conn.execute(
        update(EmbeddingMigration)
        .where(
            EmbeddingMigration.plan_id == plan_id,
            EmbeddingMigration.status == EmbeddingMigrationStatus.RUNNING,
        )
        .values(
            status=EmbeddingMigrationStatus.FAILED,
            error_reason=_ORPHAN_REASON,
            finished_at=now,
            updated_at=now,
        )
    )
    await conn.execute(
        update(IndexGeneration)
        .where(
            IndexGeneration.id == to_generation_id,
            IndexGeneration.status == GenerationStatus.BUILDING,
        )
        .values(status=GenerationStatus.FAILED)
    )
    return True


class GenerationBuildService:
    """索引代次的创建和批次写入。调用方管理事务和批次间的调度。"""

    def __init__(
        self,
        connection_for: Callable[[object], AsyncConnection],
        authz: AuthzPort,
        writer: IndexWritePort,
    ) -> None:
        self._connection_for = connection_for
        self._authz = authz
        self._writer = writer

    async def start_build(
        self, ctx: AuthContext, kb_id: UUID, fingerprint: ConfigFingerprint, tx: object
    ) -> GenerationView:
        await self._require_manage(ctx, kb_id, tx)
        conn = self._connection_for(tx)
        scope = (IndexGeneration.workspace_id == ctx.workspace_id, IndexGeneration.kb_id == kb_id)
        active = (
            await conn.execute(
                select(IndexGeneration.config_fingerprint)
                .where(*scope, IndexGeneration.status == GenerationStatus.ACTIVE)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if active is None:
            raise invalid_state("知识库需要先初始化生效索引代次。")

        active_fingerprint = ConfigFingerprint.model_validate(active)
        recipe = {"fingerprint_sha256"}
        if active_fingerprint.model_dump(exclude=recipe) == fingerprint.model_dump(exclude=recipe):
            raise invalid_state("索引配置未变化。")
        if active_fingerprint.fingerprint_sha256 == fingerprint.fingerprint_sha256:
            raise invalid_request("不同索引配置不能使用相同指纹。")

        # 在当前生效代次的行锁内检查候选代次，串行处理同一知识库的构建请求。
        existing = (
            (
                await conn.execute(
                    select(*GENERATION_VIEW_COLUMNS).where(
                        *scope, IndexGeneration.status == GenerationStatus.BUILDING
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            view = GenerationView.model_validate(existing)
            if view.config_fingerprint == fingerprint:
                return view
            raise invalid_state("该知识库已有其他构建中的索引代次。")

        result = await conn.execute(
            insert(IndexGeneration)
            .values(
                id=uuid4(),
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                config_fingerprint=fingerprint.model_dump(mode="json"),
                fingerprint_sha256=fingerprint.fingerprint_sha256,
                status=GenerationStatus.BUILDING,
            )
            .returning(*GENERATION_VIEW_COLUMNS)
        )
        return GenerationView.model_validate(result.mappings().one())

    async def write_batch(
        self,
        ctx: AuthContext,
        ref: GenerationRef,
        attempt: AttemptRef,
        entries: Sequence[SearchEntry],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> GenerationView:
        """写入已经准备好的向量批次。返回 FAILED 后由调用方提交失败状态。"""
        if (
            ref.workspace_id != ctx.workspace_id
            or attempt.workspace_id != ctx.workspace_id
            or any(
                (entry.ref.workspace_id, entry.ref.kb_id) != (ref.workspace_id, ref.kb_id)
                for entry in entries
            )
            or (migration_plan is not None and migration_plan.workspace_id != ref.workspace_id)
        ):
            raise forbidden()
        if not entries:
            raise invalid_request("构建批次至少需要一条索引。")

        await self._require_manage(ctx, ref.kb_id, tx)
        conn = self._connection_for(tx)
        candidate = await self._lock_generation(conn, ref)
        if candidate.status != GenerationStatus.BUILDING:
            raise invalid_state("仅构建中的索引代次可以写入构建批次。")

        try:
            async with conn.begin_nested():
                config_id = candidate.config_fingerprint.embedding_config_id
                if any(entry.embedding_config_id != config_id for entry in entries) or (
                    migration_plan is not None and migration_plan.to_config_id != config_id
                ):
                    raise invalid_request("向量批次或迁移计划与候选代次配置不一致。")
                written = await self._writer.upsert_pending(
                    attempt, ref.generation_id, entries, tx, migration_plan
                )
                if written != len(entries):
                    raise invalid_state("索引构建批次未完整写入。")
        except Exception as exc:
            # 批次保存点先回滚，失败标记随后写入外层事务。
            failed = await self._mark_failed(conn, ref)
            _LOG.warning(
                "index_generation_build_batch_failed",
                extra={"generation_id": str(ref.generation_id), "error_type": type(exc).__name__},
            )
            return failed
        return candidate

    async def fail_build(self, ctx: AuthContext, ref: GenerationRef, tx: object) -> GenerationView:
        """从独立事务记录解析或向量化等写入前的失败。"""
        if ref.workspace_id != ctx.workspace_id:
            raise forbidden()
        await self._require_manage(ctx, ref.kb_id, tx)
        conn = self._connection_for(tx)
        candidate = await self._lock_generation(conn, ref)
        if candidate.status == GenerationStatus.FAILED:
            return candidate
        if candidate.status != GenerationStatus.BUILDING:
            raise invalid_state("仅构建中的索引代次可以标记为失败。")
        return await self._mark_failed(conn, ref)

    async def _require_manage(self, ctx: AuthContext, kb_id: UUID, tx: object) -> None:
        if ctx.actor_type != ActorType.USER:
            raise forbidden()
        await self._authz.recheck_actor(
            ctx.workspace_id, ctx.actor_id, [kb_id], GrantLevel.MANAGE, tx
        )

    @staticmethod
    def _scope(ref: GenerationRef):
        return (
            IndexGeneration.id == ref.generation_id,
            IndexGeneration.workspace_id == ref.workspace_id,
            IndexGeneration.kb_id == ref.kb_id,
        )

    async def _lock_generation(self, conn: AsyncConnection, ref: GenerationRef) -> GenerationView:
        row = (
            (
                await conn.execute(
                    select(*GENERATION_VIEW_COLUMNS).where(*self._scope(ref)).with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise not_found()
        return GenerationView.model_validate(row)

    async def _mark_failed(self, conn: AsyncConnection, ref: GenerationRef) -> GenerationView:
        result = await conn.execute(
            update(IndexGeneration)
            .where(*self._scope(ref), IndexGeneration.status == GenerationStatus.BUILDING)
            .values(status=GenerationStatus.FAILED)
            .returning(*GENERATION_VIEW_COLUMNS)
        )
        return GenerationView.model_validate(result.mappings().one())
