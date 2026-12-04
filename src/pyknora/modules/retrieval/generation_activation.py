"""原子激活、回滚和记录知识库的索引代次。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel, Role
from pyknora.contracts.identity import AuthContext, AuthorizedScope, AuthzPort
from pyknora.contracts.knowledge import ActiveScope
from pyknora.contracts.retrieval import GenerationRef, GenerationView, MigrationLogEntry
from pyknora.modules.retrieval.generation_validation import GenerationValidationService
from pyknora.modules.retrieval.models import (
    GENERATION_VIEW_COLUMNS,
    GenerationMigration,
    IndexGeneration,
)
from pyknora.shared.web.errors import forbidden, invalid_request, invalid_state, not_found


class GenerationActivationService:
    def __init__(
        self,
        connection_for: Callable[[object], AsyncConnection],
        authz: AuthzPort,
        validation: GenerationValidationService,
        lock_active_scope: Callable[[AuthorizedScope, object], Awaitable[ActiveScope]],
        switch_embedding: Callable[[UUID, UUID, object], Awaitable[None]] | None = None,
    ) -> None:
        """发布方通过 lock_active_scope 在同一事务内保护当前库的版本集合。

        ``switch_embedding(workspace_id, model_config_id, tx)`` 在换配置时与代次
        切换同事务调用；未注入时保持旧行为（拒绝跨配置切换）。
        """
        self._connection_for = connection_for
        self._authz = authz
        self._validation = validation
        self._lock_active_scope = lock_active_scope
        self._switch_embedding = switch_embedding

    async def activate(
        self, ctx: AuthContext, kb_id: UUID, generation_id: UUID, tx: object
    ) -> GenerationView:
        return await self._transition(ctx, kb_id, generation_id, tx, rollback_reason=None)

    async def rollback(
        self, ctx: AuthContext, kb_id: UUID, to_generation_id: UUID, reason: str, tx: object
    ) -> GenerationView:
        reason = reason.strip()
        if not reason:
            raise invalid_request("回滚原因不能为空。")
        return await self._transition(ctx, kb_id, to_generation_id, tx, rollback_reason=reason)

    async def _transition(
        self,
        ctx: AuthContext,
        kb_id: UUID,
        generation_id: UUID,
        tx: object,
        *,
        rollback_reason: str | None,
    ) -> GenerationView:
        requested_at = datetime.now(UTC)
        restoring = rollback_reason is not None
        expected_status = GenerationStatus.RETIRED if restoring else GenerationStatus.BUILDING
        authorized = await self._require_admin(ctx, kb_id, tx)
        conn = self._connection_for(tx)
        scope = (IndexGeneration.workspace_id == ctx.workspace_id, IndexGeneration.kb_id == kb_id)
        generations = select(*GENERATION_VIEW_COLUMNS).where(*scope)
        target = generations.where(IndexGeneration.id == generation_id)
        current = (await conn.execute(target)).mappings().one_or_none()
        if current is None:
            raise not_found()
        proposed = GenerationView.model_validate(current)
        if proposed.status == GenerationStatus.ACTIVE:
            if restoring:
                await self._require_rollback_retry(
                    conn, ctx.workspace_id, kb_id, generation_id, rollback_reason
                )
            return proposed
        if restoring and (proposed.status != expected_status or proposed.activated_at is None):
            raise invalid_state("只能回滚到曾经生效且已退役的索引代次。")
        if not restoring and proposed.status != expected_status:
            raise invalid_state("仅构建中的索引代次可以激活。")

        ref = GenerationRef(workspace_id=ctx.workspace_id, kb_id=kb_id, generation_id=generation_id)
        prepared = await self._validation.prepare_checks(
            ref, proposed.config_fingerprint, authorized, tx
        )

        # 先保护发布范围，再锁生效与候选代次。加锁后只执行数据库操作。
        try:
            async with conn.begin_nested():
                await self._require_admin(ctx, kb_id, tx)
                active_scope = await self._lock_active_scope(authorized, tx)
                if active_scope != prepared.active:
                    raise invalid_state("生效文档版本已变化，请重新校验索引代次。")

                active = (
                    (
                        await conn.execute(
                            generations.where(
                                IndexGeneration.status == GenerationStatus.ACTIVE
                            ).with_for_update(nowait=True)
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if active is None:
                    raise invalid_state("知识库没有可切换的生效索引代次。")
                previous = GenerationView.model_validate(active)
                if previous.generation_id == generation_id:
                    if restoring:
                        await self._require_rollback_retry(
                            conn, ctx.workspace_id, kb_id, generation_id, rollback_reason
                        )
                    return previous

                locked = (
                    (await conn.execute(target.with_for_update(nowait=True)))
                    .mappings()
                    .one_or_none()
                )
                if locked is None or GenerationView.model_validate(locked) != proposed:
                    raise invalid_state("候选索引代次已变化，请重新校验。")
                config_changed = (
                    previous.config_fingerprint.embedding_config_id
                    != proposed.config_fingerprint.embedding_config_id
                )
                if config_changed and self._switch_embedding is None:
                    raise invalid_state("更换 Embedding 配置时需要先接入模型配置的同步切换。")
                report = await self._validation.report_while_locked(
                    conn, prepared, restoring=restoring
                )
                if not report.passed:
                    action = "回滚" if restoring else "激活"
                    raise invalid_state(f"索引代次对当前生效版本的校验未通过，无法{action}。")
                if config_changed:
                    # 与代次切换同事务：任一步失败整体回滚，不会出现「代次切了配置没切」。
                    await self._switch_embedding(
                        ctx.workspace_id,
                        proposed.config_fingerprint.embedding_config_id,
                        conn,
                    )

                await conn.execute(
                    update(IndexGeneration)
                    .where(
                        *scope,
                        IndexGeneration.id == previous.generation_id,
                        IndexGeneration.status == GenerationStatus.ACTIVE,
                    )
                    .values(status=GenerationStatus.RETIRED)
                )
                switched = await conn.execute(
                    update(IndexGeneration)
                    .where(
                        *scope,
                        IndexGeneration.id == generation_id,
                        IndexGeneration.status == expected_status,
                    )
                    .values(status=GenerationStatus.ACTIVE, activated_at=func.now())
                    .returning(*GENERATION_VIEW_COLUMNS)
                )
                row = switched.mappings().one_or_none()
                if row is None:
                    raise invalid_state("候选索引代次已变化，请重新校验。")

                result = GenerationView.model_validate(row)
                log = MigrationLogEntry(
                    migration_id=uuid4(),
                    kb_id=kb_id,
                    from_generation_id=previous.generation_id,
                    to_generation_id=result.generation_id,
                    from_fingerprint=previous.config_fingerprint,
                    to_fingerprint=result.config_fingerprint,
                    started_at=requested_at if restoring else proposed.created_at,
                    finished_at=datetime.now(UTC),
                    processed_documents=len(
                        {source.document_id for source in prepared.snapshot.expected_sources}
                    ),
                    validation=report,
                    operator_id=ctx.actor_id,
                    rollback_reason=rollback_reason,
                )
                fields = log.model_dump(
                    exclude={"from_fingerprint", "to_fingerprint", "validation"}
                )
                await conn.execute(
                    insert(GenerationMigration).values(
                        workspace_id=ctx.workspace_id,
                        **fields,
                        from_fingerprint=log.from_fingerprint.model_dump(mode="json"),
                        to_fingerprint=log.to_fingerprint.model_dump(mode="json"),
                        validation=log.validation.model_dump(mode="json"),
                    )
                )
                return result
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                raise invalid_state("索引代次正在更新，请重试切换。") from exc
            raise

    @staticmethod
    async def _require_rollback_retry(
        conn: AsyncConnection,
        workspace_id: UUID,
        kb_id: UUID,
        generation_id: UUID,
        reason: str,
    ) -> None:
        last = (
            await conn.execute(
                select(GenerationMigration.to_generation_id, GenerationMigration.rollback_reason)
                .where(
                    GenerationMigration.workspace_id == workspace_id,
                    GenerationMigration.kb_id == kb_id,
                )
                .order_by(
                    GenerationMigration.finished_at.desc(), GenerationMigration.migration_id.desc()
                )
                .limit(1)
            )
        ).one_or_none()
        if last is None or last.to_generation_id != generation_id or last.rollback_reason != reason:
            raise invalid_state("目标索引代次已生效，未找到与本次请求一致的回滚记录。")

    async def _require_admin(self, ctx: AuthContext, kb_id: UUID, tx: object) -> AuthorizedScope:
        if ctx.actor_type != ActorType.USER:
            raise forbidden()
        authorized = await self._authz.recheck_actor(
            ctx.workspace_id, ctx.actor_id, [kb_id], GrantLevel.MANAGE, tx
        )
        if (
            authorized.context.workspace_id != ctx.workspace_id
            or authorized.context.actor_id != ctx.actor_id
            or authorized.context.role != Role.WORKSPACE_ADMIN
            or authorized.kb_ids != [kb_id]
            or authorized.action != GrantLevel.MANAGE
        ):
            raise forbidden()
        return authorized
