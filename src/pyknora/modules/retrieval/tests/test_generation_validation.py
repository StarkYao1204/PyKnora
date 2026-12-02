"""候选代次需要通过四项校验，线上 G1 的检索结果不计入。"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Table,
    Text,
    Uuid,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthorizedScope, AuthzPort
from pyknora.contracts.knowledge import (
    ActiveScope,
    ContentReader,
    SourceExcerpt,
    SourceLocator,
    SourceRef,
)
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.devtools.fakes.content_reader import FakeContentReader
from pyknora.devtools.fakes.store import InMemoryIndexStore
from pyknora.modules.retrieval import generation_validation
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.generation_activation import GenerationActivationService
from pyknora.modules.retrieval.generation_validation import (
    GenerationValidationService,
    ValidationSample,
    ValidationSnapshot,
)
from pyknora.modules.retrieval.models import GenerationMigration, IndexGeneration
from pyknora.modules.retrieval.repository import scoped_entries


@pytest_asyncio.fixture
async def candidate_setup(monkeypatch):
    workspace, kb, generation, active_generation = (uuid.uuid4() for _ in range(4))
    source = SourceRef(
        workspace_id=workspace,
        kb_id=kb,
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )
    fingerprint = ConfigFingerprint(
        chunk_size=10,
        chunk_overlap=2,
        embedding_config_id=uuid.uuid4(),
        preprocessing_version="v2",
        fingerprint_sha256="a" * 64,
    )
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=workspace,
        role=Role.WORKSPACE_ADMIN,
    )
    authorized = AuthorizedScope(context=ctx, kb_ids=[kb], action=GrantLevel.MANAGE)
    active = ActiveScope(scope=authorized, active_version_ids=frozenset({source.version_id}))
    expected = frozenset({source})
    sample = ValidationSample(
        batch=EmbeddingBatch(
            model_config_id=fingerprint.embedding_config_id, dimension=2, vectors=[[0.8, 0.6]]
        ),
        keyword_tokens=("差旅",),
        expected_hits=expected,
    )
    snapshot_for = AsyncMock(return_value=ValidationSnapshot(expected, (sample,)))
    authz = Mock(spec=AuthzPort)
    authz.recheck_actor = AsyncMock(return_value=authorized)
    content = Mock(spec=ContentReader)
    content.active_scope = AsyncMock(return_value=active)
    content.get_excerpt = AsyncMock(
        return_value=SourceExcerpt(
            ref=source,
            title="差旅制度",
            text="住宿报销上限",
            locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
        )
    )
    hit = SourceKey(**source.model_dump())
    search = AsyncMock(return_value=[IndexHit(hit, "vector", 0.95), IndexHit(hit, "keyword", 0.8)])
    monkeypatch.setattr(generation_validation, "search_index", search)

    entries = Table(
        "search_entries",
        MetaData(),
        *(Column(field, Uuid(), nullable=False) for field in SourceKey._fields),
        Column("generation_id", Uuid(), nullable=False),
        Column("embedding_config_id", Uuid(), nullable=False),
        Column("dimension", Integer(), nullable=False),
        Column("embedding", Text(), nullable=False),
        Column("keyword_terms", Text(), nullable=False),
    )
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(entries.create)
            await conn.run_sync(IndexGeneration.__table__.create)
            await conn.run_sync(GenerationMigration.__table__.create)
            await conn.execute(
                insert(IndexGeneration),
                [
                    {
                        "id": gen,
                        "workspace_id": workspace,
                        "kb_id": kb,
                        "status": status,
                        "config_fingerprint": fingerprint.model_dump(mode="json"),
                        "fingerprint_sha256": fingerprint.fingerprint_sha256,
                        "activated_at": datetime.now(UTC)
                        if status == GenerationStatus.ACTIVE
                        else None,
                    }
                    for gen, status in (
                        (generation, GenerationStatus.BUILDING),
                        (active_generation, GenerationStatus.ACTIVE),
                    )
                ],
            )
            await conn.execute(
                insert(entries),
                [
                    source.model_dump()
                    | {
                        "generation_id": gen,
                        "embedding_config_id": fingerprint.embedding_config_id,
                        "dimension": 2,
                        "embedding": "[0.8,0.6]",
                        "keyword_terms": "差旅",
                    }
                    for gen in (generation, active_generation)
                ],
            )
            service = GenerationValidationService(lambda tx: tx, authz, content, snapshot_for)
            lock_active_scope = AsyncMock(return_value=active)
            activation = GenerationActivationService(
                lambda tx: tx, authz, service, lock_active_scope
            )
            yield SimpleNamespace(
                service=service,
                ctx=ctx,
                authz=authz,
                conn=conn,
                entries=entries,
                generation=generation,
                active_generation=active_generation,
                scope=active,
                content=content,
                snapshot_for=snapshot_for,
                source=source,
                search=search,
                activation=activation,
                lock_active_scope=lock_active_scope,
                fingerprint=fingerprint,
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_validation_checks_candidate_routes_without_activating_it(candidate_setup):
    setup = candidate_setup
    report = await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert all(report.model_dump().values())
    setup.content.get_excerpt.assert_awaited_once_with(setup.ctx, setup.source)
    setup.search.assert_awaited_once()
    assert setup.search.await_args.kwargs["validation_generation_id"] == setup.generation
    assert (
        await setup.conn.scalar(
            select(IndexGeneration.id).where(IndexGeneration.status == GenerationStatus.ACTIVE)
        )
        == setup.active_generation
    )


@pytest.mark.asyncio
async def test_count_differs_when_only_g1_has_expected_entries(candidate_setup):
    setup = candidate_setup
    await setup.conn.execute(
        delete(setup.entries).where(setup.entries.c.generation_id == setup.generation)
    )
    report = await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert not report.count_ok and report.isolation_ok and not report.passed
    setup.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_validation_flags_cross_workspace_entry_before_sample_recall(candidate_setup):
    setup = candidate_setup
    await setup.conn.execute(
        insert(setup.entries),
        setup.source.model_dump()
        | {
            "workspace_id": uuid.uuid4(),
            "chunk_id": uuid.uuid4(),
            "generation_id": setup.generation,
            "embedding_config_id": setup.fingerprint.embedding_config_id,
            "dimension": 2,
            "embedding": "[0.8,0.6]",
            "keyword_terms": "差旅",
        },
    )
    report = await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert not report.isolation_ok and not report.passed
    setup.search.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("broken_reference", ["gone", "replaced"])
async def test_reference_must_still_resolve_in_the_current_version(
    candidate_setup, broken_reference
):
    setup = candidate_setup
    if broken_reference == "gone":
        setup.content.get_excerpt.side_effect = DomainError("NOT_FOUND", "引用已失效。")
    else:
        updated = setup.scope.model_copy(update={"active_version_ids": frozenset({uuid.uuid4()})})
        setup.content.active_scope.side_effect = [setup.scope, updated]
    report = await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert report.count_ok and report.isolation_ok and not report.reference_integrity_ok
    assert not report.passed
    setup.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_sample_requires_expected_hit_in_both_routes(candidate_setup):
    setup = candidate_setup
    setup.search.return_value = [IndexHit(SourceKey(**setup.source.model_dump()), "vector", 0.97)]
    report = await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert report.count_ok and report.isolation_ok and report.reference_integrity_ok
    assert not report.sample_search_ok and not report.passed


@pytest.mark.asyncio
async def test_denied_validation_does_not_read_references_or_execute_samples(candidate_setup):
    setup = candidate_setup
    setup.authz.recheck_actor.side_effect = DomainError("FORBIDDEN", "无权访问该资源。")
    with pytest.raises(DomainError) as error:
        await setup.service.validate(setup.ctx, setup.generation, setup.conn)
    assert error.value.status == 404
    setup.snapshot_for.assert_not_awaited()
    setup.content.get_excerpt.assert_not_awaited()
    setup.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_activation_revalidates_then_retires_g1_and_keeps_its_entries(candidate_setup):
    setup = candidate_setup
    kb = setup.source.kb_id
    active = await setup.activation.activate(setup.ctx, kb, setup.generation, setup.conn)
    assert active.generation_id == setup.generation and active.status == GenerationStatus.ACTIVE
    assert active.activated_at is not None
    setup.lock_active_scope.assert_awaited_once_with(setup.scope.scope, setup.conn)
    setup.search.assert_awaited_once()
    rows = await setup.conn.execute(select(IndexGeneration.id, IndexGeneration.status))
    assert {key: status for key, status in rows} == {
        setup.active_generation: GenerationStatus.RETIRED,
        setup.generation: GenerationStatus.ACTIVE,
    }
    assert (await setup.conn.scalars(select(setup.entries.c.generation_id))).all().count(
        setup.active_generation
    ) == 1
    again = await setup.activation.activate(setup.ctx, kb, setup.generation, setup.conn)
    assert again == active
    setup.search.assert_awaited_once()
    log = (await setup.conn.execute(select(GenerationMigration.__table__))).mappings().one()
    assert (log.from_generation_id, log.to_generation_id, log.operator_id, log.rollback_reason) == (
        setup.active_generation,
        setup.generation,
        setup.ctx.actor_id,
        None,
    )
    assert log.processed_documents == 1 and log.validation["passed"]
    assert log.from_fingerprint == log.to_fingerprint == setup.fingerprint.model_dump(mode="json")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["new_version", "sample_miss", "different_embedding"])
async def test_activation_rejects_stale_or_incompatible_candidate(candidate_setup, failure):
    setup = candidate_setup
    kb = setup.source.kb_id
    if failure == "new_version":
        setup.lock_active_scope.return_value = setup.scope.model_copy(
            update={"active_version_ids": frozenset({uuid.uuid4()})}
        )
        pattern = "生效文档版本已变化"
    elif failure == "sample_miss":
        setup.search.return_value = []
        pattern = "校验未通过"
    else:
        other_config = setup.fingerprint.model_copy(update={"embedding_config_id": uuid.uuid4()})
        await setup.conn.execute(
            update(IndexGeneration)
            .where(IndexGeneration.id == setup.generation)
            .values(config_fingerprint=other_config.model_dump(mode="json"))
        )
        pattern = "需要先接入模型配置的同步切换"

    with pytest.raises(DomainError, match=pattern):
        await setup.activation.activate(setup.ctx, kb, setup.generation, setup.conn)
    rows = await setup.conn.execute(select(IndexGeneration.id, IndexGeneration.status))
    assert {key: status for key, status in rows} == {
        setup.active_generation: GenerationStatus.ACTIVE,
        setup.generation: GenerationStatus.BUILDING,
    }


@pytest.mark.asyncio
async def test_activation_rolls_back_g1_retirement_when_final_update_fails(candidate_setup):
    setup = candidate_setup
    await setup.conn.exec_driver_sql("""
        CREATE TRIGGER reject_g2_activation
        BEFORE UPDATE OF status ON index_generations
        WHEN OLD.status = 'BUILDING' AND NEW.status = 'ACTIVE'
        BEGIN
          SELECT RAISE(ABORT, 'simulated activation failure');
        END
    """)
    with pytest.raises(IntegrityError, match="simulated activation failure"):
        await setup.activation.activate(setup.ctx, setup.source.kb_id, setup.generation, setup.conn)
    rows = await setup.conn.execute(select(IndexGeneration.id, IndexGeneration.status))
    assert {key: status for key, status in rows} == {
        setup.active_generation: GenerationStatus.ACTIVE,
        setup.generation: GenerationStatus.BUILDING,
    }


@pytest.mark.asyncio
async def test_activation_requires_current_workspace_admin(candidate_setup):
    setup = candidate_setup
    contributor = setup.ctx.model_copy(update={"role": Role.CONTRIBUTOR})
    setup.authz.recheck_actor.return_value = setup.scope.scope.model_copy(
        update={"context": contributor}
    )
    with pytest.raises(DomainError) as error:
        await setup.activation.activate(setup.ctx, setup.source.kb_id, setup.generation, setup.conn)
    assert error.value.status == 403
    setup.snapshot_for.assert_not_awaited()
    setup.lock_active_scope.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth12_rollback_keeps_deleted_chunks_and_revoked_access_invisible(candidate_setup):
    setup = candidate_setup
    workspace, kb = setup.source.workspace_id, setup.source.kb_id
    await setup.activation.activate(setup.ctx, kb, setup.generation, setup.conn)
    archived = setup.source.model_copy(
        update={
            "document_id": uuid.uuid4(),
            "version_id": uuid.uuid4(),
            "chunk_id": uuid.uuid4(),
        }
    )
    await setup.conn.execute(
        insert(setup.entries),
        [
            archived.model_dump()
            | {
                "generation_id": gen,
                "embedding_config_id": setup.fingerprint.embedding_config_id,
                "dimension": 2,
                "embedding": "[0.8,0.6]",
                "keyword_terms": "差旅",
            }
            for gen in (setup.active_generation, setup.generation)
        ],
    )

    authz = FakeAuthzPort()
    authz.register_kb(workspace, kb)
    authz.set_member(workspace, setup.ctx.actor_id, Role.WORKSPACE_ADMIN)
    reader_ctx, revoked_ctx = (
        setup.ctx.model_copy(update={"actor_id": uuid.uuid4(), "role": Role.KNOWLEDGE_USER})
        for _ in range(2)
    )
    for ctx in (reader_ctx, revoked_ctx):
        authz.set_member(workspace, ctx.actor_id, Role.KNOWLEDGE_USER)
        authz.set_grant(workspace, kb, ctx.actor_id, GrantLevel.READ)
    content = FakeContentReader(authz=authz, store=InMemoryIndexStore())
    for source in (setup.source, archived):
        content.register_active_version(workspace, kb, source.document_id, source.version_id)
        content.register_chunk(
            source,
            title="差旅制度",
            text="测试片段",
            locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
        )

    async def visible_refs(context):
        authorized = await authz.require_kbs(context, [kb], GrantLevel.READ)
        active = await content.active_scope(authorized, setup.conn)
        columns = setup.entries.c
        active_versions = (
            select(columns.workspace_id, columns.kb_id, columns.document_id, columns.version_id)
            .where(
                columns.workspace_id == workspace,
                columns.kb_id.in_(authorized.kb_ids),
                columns.version_id.in_(active.active_version_ids),
            )
            .distinct()
        )
        batch = EmbeddingBatch(
            model_config_id=setup.fingerprint.embedding_config_id, dimension=2, vectors=[[0.8, 0.6]]
        )
        results = await setup.conn.execute(
            scoped_entries(workspace, authorized.kb_ids, active_versions, batch)
        )
        return {row.chunk_id for row in results}

    assert await visible_refs(reader_ctx) == {setup.source.chunk_id, archived.chunk_id}
    assert (await content.get_excerpt(reader_ctx, archived)).ref == archived
    assert await visible_refs(revoked_ctx) == {setup.source.chunk_id, archived.chunk_id}
    content.deactivate_document(workspace, kb, archived.document_id)
    authz.revoke_grant(workspace, kb, revoked_ctx.actor_id)

    validator = GenerationValidationService(lambda tx: tx, authz, content, setup.snapshot_for)
    activation = GenerationActivationService(lambda tx: tx, authz, validator, content.active_scope)
    reverted = await activation.rollback(
        setup.ctx, kb, setup.active_generation, "切换回归", setup.conn
    )
    assert reverted.status == GenerationStatus.ACTIVE
    assert await visible_refs(reader_ctx) == {setup.source.chunk_id}
    assert (
        await setup.conn.scalar(
            select(func.count())
            .select_from(setup.entries)
            .where(
                setup.entries.c.chunk_id == archived.chunk_id,
                setup.entries.c.generation_id == setup.active_generation,
            )
        )
        == 1
    )
    with pytest.raises(DomainError, match="no longer active"):
        await content.get_excerpt(reader_ctx, archived)
    with pytest.raises(DomainError) as denied_search:
        await visible_refs(revoked_ctx)
    with pytest.raises(DomainError) as denied_excerpt:
        await content.get_excerpt(revoked_ctx, setup.source)
    assert denied_search.value.code == denied_excerpt.value.code == "FORBIDDEN"

    again = await activation.rollback(
        setup.ctx, kb, setup.active_generation, "切换回归", setup.conn
    )
    assert again == reverted
    logs = (await setup.conn.execute(select(GenerationMigration.__table__))).mappings().all()
    assert len(logs) == 2
    rollback_log = next(log for log in logs if log.rollback_reason)
    assert (rollback_log.from_generation_id, rollback_log.to_generation_id) == (
        setup.generation,
        setup.active_generation,
    )
    assert rollback_log.processed_documents == 1 and rollback_log.validation["passed"]
    assert (
        rollback_log.rollback_reason == "切换回归"
        and rollback_log.operator_id == setup.ctx.actor_id
    )


@pytest.mark.asyncio
async def test_failed_rollback_log_does_not_change_the_active_generation(candidate_setup):
    setup = candidate_setup
    kb = setup.source.kb_id
    await setup.activation.activate(setup.ctx, kb, setup.generation, setup.conn)
    await setup.conn.exec_driver_sql("""
        CREATE TRIGGER reject_rollback_log
        BEFORE INSERT ON generation_migrations
        WHEN NEW.rollback_reason IS NOT NULL
        BEGIN SELECT RAISE(ABORT, 'simulated rollback log failure'); END
    """)
    with pytest.raises(IntegrityError, match="simulated rollback log failure"):
        await setup.activation.rollback(
            setup.ctx, kb, setup.active_generation, "校验失败", setup.conn
        )
    assert (
        await setup.conn.scalar(
            select(IndexGeneration.id).where(IndexGeneration.status == GenerationStatus.ACTIVE)
        )
        == setup.generation
    )
    assert await setup.conn.scalar(select(func.count()).select_from(GenerationMigration)) == 1
