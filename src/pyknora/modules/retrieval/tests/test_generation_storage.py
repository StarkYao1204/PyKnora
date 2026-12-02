"""验证代次表允许历史代次并存，且每个库只有一个生效代次。"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import Column, MetaData, Table, Uuid, create_engine, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.retrieval import ConfigFingerprint, GenerationRef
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
