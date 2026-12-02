"""在候选索引代次上验证完整性与样本检索。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthorizedScope, AuthzPort
from pyknora.contracts.knowledge import ActiveScope, ContentReader, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint, GenerationRef, ValidationReport
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.repository import (
    candidate_versions,
    generation_sources,
    search_index,
)
from pyknora.shared.web.errors import forbidden, invalid_state, not_found


@dataclass(frozen=True, slots=True)
class ValidationSample:
    batch: EmbeddingBatch
    keyword_tokens: tuple[str, ...]
    expected_hits: frozenset[SourceRef]


@dataclass(frozen=True, slots=True)
class ValidationSnapshot:
    """来自源数据的预期切片与预先计算的检索样本。"""

    expected_sources: frozenset[SourceRef]
    samples: tuple[ValidationSample, ...]


@dataclass(frozen=True, slots=True)
class PreparedGenerationChecks:
    ref: GenerationRef
    fingerprint: ConfigFingerprint
    active: ActiveScope
    snapshot: ValidationSnapshot
    expected_in_scope: bool
    sources_ok: bool


class GenerationValidationService:
    def __init__(
        self,
        connection_for: Callable[[object], AsyncConnection],
        authz: AuthzPort,
        content: ContentReader,
        snapshot_for: Callable[
            [GenerationRef, ConfigFingerprint, ActiveScope, object], Awaitable[ValidationSnapshot]
        ],
    ) -> None:
        self._connection_for = connection_for
        self._authz = authz
        self._content = content
        self._snapshot_for = snapshot_for

    async def validate(self, ctx: AuthContext, generation_id: UUID, tx: object) -> ValidationReport:
        if ctx.actor_type != ActorType.USER:
            raise forbidden()

        conn = self._connection_for(tx)
        generation = select(
            IndexGeneration.kb_id, IndexGeneration.config_fingerprint, IndexGeneration.status
        ).where(
            IndexGeneration.workspace_id == ctx.workspace_id, IndexGeneration.id == generation_id
        )
        candidate = (await conn.execute(generation)).one_or_none()
        if candidate is None:
            raise not_found()

        try:
            authorized = await self._authz.recheck_actor(
                ctx.workspace_id, ctx.actor_id, [candidate.kb_id], GrantLevel.MANAGE, tx
            )
        except DomainError as exc:
            if exc.status == 403:
                raise not_found() from None
            raise
        if (
            authorized.context.workspace_id != ctx.workspace_id
            or authorized.context.actor_id != ctx.actor_id
            or authorized.kb_ids != [candidate.kb_id]
            or authorized.action != GrantLevel.MANAGE
        ):
            raise not_found()
        if candidate.status != GenerationStatus.BUILDING:
            raise invalid_state("仅构建中的索引代次可以校验。")

        ref = GenerationRef(
            workspace_id=ctx.workspace_id, kb_id=candidate.kb_id, generation_id=generation_id
        )
        fingerprint = ConfigFingerprint.model_validate(candidate.config_fingerprint)
        prepared = await self.prepare_checks(ref, fingerprint, authorized, tx)

        # 外部来源读取完成后再加锁，避免持锁等待解析、向量化或原文读取。
        locked = (await conn.execute(generation.with_for_update())).one_or_none()
        if locked != candidate:
            raise invalid_state("索引代次已变化，请重新校验。")
        return await self.report_while_locked(conn, prepared)

    async def prepare_checks(
        self,
        ref: GenerationRef,
        fingerprint: ConfigFingerprint,
        authorized: AuthorizedScope,
        tx: object,
    ) -> PreparedGenerationChecks:
        """取得独立来源快照、有效引用和预计算样本，不持索引行锁。"""
        active = await self._content.active_scope(authorized, tx)
        if active.scope != authorized:
            raise forbidden()
        snapshot = await self._snapshot_for(ref, fingerprint, active, tx)
        expected = snapshot.expected_sources
        expected_in_scope = all(
            (item.workspace_id, item.kb_id) == (ref.workspace_id, ref.kb_id) for item in expected
        )
        expected_versions = {item.version_id for item in expected}
        sources_ok = (
            expected_in_scope
            and expected_versions == active.active_version_ids
            and await self._references_exist(authorized.context, expected)
        )
        sources_ok = sources_ok and await self._content.active_scope(authorized, tx) == active
        return PreparedGenerationChecks(
            ref, fingerprint, active, snapshot, expected_in_scope, sources_ok
        )

    async def report_while_locked(
        self, conn: AsyncConnection, prepared: PreparedGenerationChecks, *, restoring: bool = False
    ) -> ValidationReport:
        """对已锁定的候选代次执行数据库检查，不调用外部来源。"""
        ref = prepared.ref
        expected = prepared.snapshot.expected_sources
        actual = await generation_sources(conn, ref.generation_id)
        isolation_ok = prepared.expected_in_scope and all(
            (item.workspace_id, item.kb_id) == (ref.workspace_id, ref.kb_id) for item in actual
        )
        if restoring:
            # 历史代次可以保留已失效版本，回滚校验与召回只考虑当前生效版本。
            actual = [
                item for item in actual if item.version_id in prepared.active.active_version_ids
            ]
        count_ok = len(actual) == len(expected)
        reference_integrity_ok = isolation_ok and prepared.sources_ok and set(actual) == expected
        sample_search_ok = reference_integrity_ok and await self._samples_match(
            conn, ref, prepared.fingerprint, prepared.active, prepared.snapshot
        )

        return ValidationReport(
            count_ok=count_ok,
            isolation_ok=isolation_ok,
            reference_integrity_ok=reference_integrity_ok,
            sample_search_ok=sample_search_ok,
            passed=count_ok and isolation_ok and reference_integrity_ok and sample_search_ok,
        )

    async def _references_exist(self, ctx: AuthContext, sources: frozenset[SourceRef]) -> bool:
        for source in sources:
            try:
                excerpt = await self._content.get_excerpt(ctx, source)
            except DomainError as exc:
                if exc.status in {403, 404, 410}:
                    return False
                raise
            if excerpt.ref != source:
                return False
        return True

    @staticmethod
    async def _samples_match(
        conn: AsyncConnection,
        ref: GenerationRef,
        fingerprint: ConfigFingerprint,
        active: ActiveScope,
        snapshot: ValidationSnapshot,
    ) -> bool:
        if not snapshot.samples:
            return not snapshot.expected_sources

        versions = candidate_versions(ref, active.active_version_ids)
        for sample in snapshot.samples:
            if (
                sample.batch.model_config_id != fingerprint.embedding_config_id
                or len(sample.batch.vectors) != 1
                or not any(sample.batch.vectors[0])
                or not sample.keyword_tokens
                or not sample.expected_hits <= snapshot.expected_sources
                or (not sample.expected_hits and snapshot.expected_sources)
            ):
                return False
            hits = await search_index(
                conn,
                workspace_id=ref.workspace_id,
                kb_ids=[ref.kb_id],
                active_versions=versions,
                batch=sample.batch,
                keyword_tokens=sample.keyword_tokens,
                limit=20,
                validation_generation_id=ref.generation_id,
            )
            vector = {SourceRef(**hit.source._asdict()) for hit in hits if hit.route == "vector"}
            keyword = {SourceRef(**hit.source._asdict()) for hit in hits if hit.route == "keyword"}
            if not (
                (vector | keyword) <= snapshot.expected_sources
                and sample.expected_hits <= (vector & keyword)
            ):
                return False
        return True
