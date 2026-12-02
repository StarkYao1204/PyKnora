"""验证代次表允许历史代次并存，且每个库只有一个生效代次。"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from sqlalchemy import Column, MetaData, Table, Uuid, create_engine, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.knowledge import AttemptRef, SourceRef
from pyknora.contracts.retrieval import (
    ConfigFingerprint,
    GenerationRef,
    IndexWritePort,
    SearchEntry,
)
from pyknora.modules.retrieval.generation_build import GenerationBuildService
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.repository import initialize_g1


@pytest.fixture
def fingerprint() -> ConfigFingerprint:
    return ConfigFingerprint(
        chunk_size=10,
        chunk_overlap=2,
        embedding_config_id=uuid.uuid4(),
        preprocessing_version="v1",
        fingerprint_sha256="a" * 64,
    )


def test_only_one_generation_can_be_active_per_workspace_and_kb(fingerprint) -> None:
    workspace_id, kb_id = uuid.uuid4(), uuid.uuid4()
    engine = create_engine("sqlite://")
    table = IndexGeneration.__table__

    with engine.begin() as conn:
        table.create(conn)

        def add_generation(workspace: uuid.UUID, kb: uuid.UUID, status: GenerationStatus) -> None:
            conn.execute(
                insert(table),
                {
                    "id": uuid.uuid4(),
                    "workspace_id": workspace,
                    "kb_id": kb,
                    "config_fingerprint": fingerprint.model_dump(mode="json"),
                    "fingerprint_sha256": fingerprint.fingerprint_sha256,
                    "status": status,
                },
            )

        add_generation(workspace_id, kb_id, GenerationStatus.ACTIVE)
        add_generation(workspace_id, kb_id, GenerationStatus.BUILDING)
        add_generation(workspace_id, kb_id, GenerationStatus.RETIRED)
        add_generation(workspace_id, uuid.uuid4(), GenerationStatus.ACTIVE)
        add_generation(uuid.uuid4(), kb_id, GenerationStatus.ACTIVE)
        with pytest.raises(IntegrityError, match="UNIQUE constraint failed"):
            add_generation(workspace_id, kb_id, GenerationStatus.ACTIVE)


@pytest_asyncio.fixture
async def legacy_index():
    entries = Table(
        "search_entries",
        MetaData(),
        Column("workspace_id", Uuid(), nullable=False),
        Column("kb_id", Uuid(), nullable=False),
        Column("generation_id", Uuid()),
        Column("embedding_config_id", Uuid(), nullable=False),
    )
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(entries.create)
            await connection.run_sync(IndexGeneration.__table__.create)
            yield connection, entries
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_g1_initializes_an_empty_kb_and_does_not_replace_the_active_generation(
    legacy_index, fingerprint
):
    connection, _ = legacy_index
    ref = GenerationRef(workspace_id=uuid.uuid4(), kb_id=uuid.uuid4(), generation_id=uuid.uuid4())

    assert await initialize_g1(connection, ref, fingerprint) == 0
    generation = ref.model_copy(update={"generation_id": uuid.uuid4()})
    with pytest.raises(ValueError, match="知识库已有不同的生效代次"):
        await initialize_g1(connection, generation, fingerprint)

    assert await connection.scalar(select(IndexGeneration.id)) == ref.generation_id


@pytest.mark.asyncio
async def test_g1_adopts_only_its_own_legacy_rows_and_can_be_retried(legacy_index, fingerprint):
    connection, entries = legacy_index
    ref = GenerationRef(workspace_id=uuid.uuid4(), kb_id=uuid.uuid4(), generation_id=uuid.uuid4())
    other_workspace_id = uuid.uuid4()
    await connection.execute(
        insert(entries),
        [
            {
                "workspace_id": workspace_id,
                "kb_id": ref.kb_id,
                "embedding_config_id": fingerprint.embedding_config_id,
            }
            for workspace_id in (ref.workspace_id, other_workspace_id)
        ],
    )

    assert await initialize_g1(connection, ref, fingerprint) == 1
    assert await initialize_g1(connection, ref, fingerprint) == 0
    adopted = await connection.execute(select(entries.c.workspace_id, entries.c.generation_id))
    assert {workspace: generation for workspace, generation in adopted} == {
        ref.workspace_id: ref.generation_id,
        other_workspace_id: None,
    }
    assert await connection.scalar(select(IndexGeneration.status)) == GenerationStatus.ACTIVE


@pytest.mark.asyncio
async def test_g1_rejects_incompatible_legacy_config_without_activating_generation(
    legacy_index, fingerprint
):
    connection, entries = legacy_index
    ref = GenerationRef(workspace_id=uuid.uuid4(), kb_id=uuid.uuid4(), generation_id=uuid.uuid4())
    await connection.execute(
        insert(entries),
        {"workspace_id": ref.workspace_id, "kb_id": ref.kb_id, "embedding_config_id": uuid.uuid4()},
    )

    with pytest.raises(ValueError, match="配置与 G1 指纹不一致"):
        await initialize_g1(connection, ref, fingerprint)

    assert await connection.scalar(select(IndexGeneration.id)) is None
    assert await connection.scalar(select(entries.c.generation_id)) is None


@pytest_asyncio.fixture
async def build_setup(legacy_index, fingerprint):
    conn, entries = legacy_index
    g1 = GenerationRef(workspace_id=uuid.uuid4(), kb_id=uuid.uuid4(), generation_id=uuid.uuid4())
    await initialize_g1(conn, g1, fingerprint)
    await conn.execute(
        insert(entries),
        {
            "workspace_id": g1.workspace_id,
            "kb_id": g1.kb_id,
            "generation_id": g1.generation_id,
            "embedding_config_id": fingerprint.embedding_config_id,
        },
    )
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=g1.workspace_id,
    )
    authz = Mock(spec=AuthzPort)
    authz.recheck_actor = AsyncMock()
    writer = Mock(spec=IndexWritePort)
    writer.upsert_pending = AsyncMock(return_value=1)
    service = GenerationBuildService(lambda tx: tx, authz, writer)
    target = fingerprint.model_copy(update={"chunk_size": 12, "fingerprint_sha256": "b" * 64})
    return SimpleNamespace(
        conn=conn,
        entries=entries,
        g1=g1,
        ctx=ctx,
        authz=authz,
        writer=writer,
        service=service,
        fingerprint=fingerprint,
        target=target,
    )


@pytest.mark.asyncio
async def test_start_build_preserves_active_generation_and_reuses_pending_generation(build_setup):
    setup = build_setup
    service, ctx, kb = setup.service, setup.ctx, setup.g1.kb_id
    g2 = await service.start_build(ctx, kb, setup.target, setup.conn)
    assert g2.status == GenerationStatus.BUILDING
    assert g2.generation_id != setup.g1.generation_id
    assert g2.activated_at is None
    assert (
        await service.start_build(ctx, kb, setup.target, setup.conn)
    ).generation_id == g2.generation_id
    alternate = setup.target.model_copy(update={"chunk_size": 14, "fingerprint_sha256": "c" * 64})
    with pytest.raises(DomainError, match="已有其他构建中"):
        await service.start_build(ctx, kb, alternate, setup.conn)
    same_recipe = setup.fingerprint.model_copy(update={"fingerprint_sha256": "d" * 64})
    with pytest.raises(DomainError, match="配置未变化"):
        await service.start_build(ctx, kb, same_recipe, setup.conn)
    assert (
        await setup.conn.scalar(
            select(IndexGeneration.id).where(IndexGeneration.status == GenerationStatus.ACTIVE)
        )
        == setup.g1.generation_id
    )
    setup.authz.recheck_actor.assert_awaited_with(
        ctx.workspace_id, ctx.actor_id, [kb], GrantLevel.MANAGE, setup.conn
    )


@pytest.mark.asyncio
async def test_start_build_denied_without_current_manage_permission(build_setup):
    setup = build_setup
    setup.authz.recheck_actor.side_effect = DomainError("FORBIDDEN", "无权访问该资源。")
    with pytest.raises(DomainError) as exc:
        await setup.service.start_build(setup.ctx, setup.g1.kb_id, setup.target, setup.conn)
    assert exc.value.status == 403
    assert (
        await setup.conn.scalar(
            select(IndexGeneration.id).where(IndexGeneration.status == GenerationStatus.BUILDING)
        )
        is None
    )


@pytest.mark.asyncio
async def test_failed_build_rolls_back_its_batch_and_preserves_g1(build_setup):
    setup = build_setup
    active = setup.g1
    g2 = await setup.service.start_build(setup.ctx, active.kb_id, setup.target, setup.conn)
    candidate = active.model_copy(update={"generation_id": g2.generation_id})
    entry = SearchEntry(
        ref=SourceRef(
            workspace_id=active.workspace_id,
            kb_id=active.kb_id,
            document_id=uuid.uuid4(),
            version_id=uuid.uuid4(),
            chunk_id=uuid.uuid4(),
        ),
        embedding_config_id=setup.target.embedding_config_id,
        dimension=2,
        embedding=[0.5, 0.9],
        keyword_tokens=["差旅"],
    )
    attempt = AttemptRef(
        workspace_id=active.workspace_id,
        job_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
        attempt_no=1,
        target_id=entry.ref.version_id,
    )

    async def fail_after_writing(_attempt, generation_id, _entries, tx, _plan):
        await tx.execute(
            insert(setup.entries),
            {
                "workspace_id": active.workspace_id,
                "kb_id": active.kb_id,
                "generation_id": generation_id,
                "embedding_config_id": setup.target.embedding_config_id,
            },
        )
        raise RuntimeError("模拟索引构建批次未完整写入")

    setup.writer.upsert_pending.side_effect = fail_after_writing
    failure = await setup.service.write_batch(setup.ctx, candidate, attempt, [entry], setup.conn)
    assert failure.status == GenerationStatus.FAILED
    assert (await setup.conn.scalars(select(setup.entries.c.generation_id))).all() == [
        active.generation_id
    ]
    assert (
        await setup.conn.scalar(
            select(IndexGeneration.status).where(IndexGeneration.id == active.generation_id)
        )
        == GenerationStatus.ACTIVE
    )
    setup.writer.upsert_pending.assert_awaited_once_with(
        attempt, candidate.generation_id, [entry], setup.conn, None
    )
    retried = await setup.service.start_build(setup.ctx, active.kb_id, setup.target, setup.conn)
    assert (
        retried.status == GenerationStatus.BUILDING
        and retried.generation_id != candidate.generation_id
    )


@pytest.mark.asyncio
async def test_prewrite_failure_is_idempotent_and_cannot_mark_active_generation_failed(build_setup):
    setup = build_setup
    g2 = await setup.service.start_build(setup.ctx, setup.g1.kb_id, setup.target, setup.conn)
    candidate = setup.g1.model_copy(update={"generation_id": g2.generation_id})
    with pytest.raises(DomainError, match="仅构建中的索引代次"):
        await setup.service.fail_build(setup.ctx, setup.g1, setup.conn)
    assert (
        await setup.service.fail_build(setup.ctx, candidate, setup.conn)
    ).status == GenerationStatus.FAILED
    assert (
        await setup.service.fail_build(setup.ctx, candidate, setup.conn)
    ).status == GenerationStatus.FAILED
