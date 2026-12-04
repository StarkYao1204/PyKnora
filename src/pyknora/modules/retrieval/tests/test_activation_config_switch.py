"""激活 / 回滚时，Embedding 配置与代次在同一事务切换。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel, Role
from pyknora.contracts.identity import AuthContext, AuthorizedScope
from pyknora.contracts.knowledge import ActiveScope
from pyknora.contracts.retrieval import ConfigFingerprint, ValidationReport
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.modules.retrieval.generation_activation import GenerationActivationService
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.shared.db.base import Base


def _fingerprint(config_id: uuid.UUID, sha: str) -> ConfigFingerprint:
    return ConfigFingerprint(
        chunk_size=800,
        chunk_overlap=80,
        embedding_config_id=config_id,
        preprocessing_version="v1",
        fingerprint_sha256=sha,
    )


class _Validation:
    def __init__(self, active: ActiveScope) -> None:
        self._active = active

    async def prepare_checks(self, ref, fingerprint, authorized, tx):
        del authorized, tx
        return SimpleNamespace(
            ref=ref,
            fingerprint=fingerprint,
            active=self._active,
            snapshot=SimpleNamespace(expected_sources=frozenset()),
            expected_in_scope=True,
            sources_ok=True,
        )

    async def report_while_locked(self, conn, prepared, *, restoring=False):
        del conn, prepared, restoring
        return ValidationReport(
            count_ok=True,
            isolation_ok=True,
            reference_integrity_ok=True,
            sample_search_ok=True,
            passed=True,
        )


@pytest.fixture
async def setup():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    workspace_id, kb_id = uuid.uuid4(), uuid.uuid4()
    admin_id = uuid.uuid4()
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=admin_id,
        workspace_id=workspace_id,
        role=Role.WORKSPACE_ADMIN,
    )
    authz = FakeAuthzPort()
    authz.set_member(workspace_id, admin_id, Role.WORKSPACE_ADMIN)
    authz.register_kb(workspace_id, kb_id)

    config_a, config_b = uuid.uuid4(), uuid.uuid4()
    fp_a, fp_b = _fingerprint(config_a, "a" * 64), _fingerprint(config_b, "b" * 64)
    g1, g2 = uuid.uuid4(), uuid.uuid4()
    async with factory() as db:
        db.add_all(
            [
                IndexGeneration(
                    id=g1,
                    workspace_id=workspace_id,
                    kb_id=kb_id,
                    config_fingerprint=fp_a.model_dump(mode="json"),
                    fingerprint_sha256=fp_a.fingerprint_sha256,
                    status=GenerationStatus.ACTIVE,
                    activated_at=datetime.now(UTC),
                ),
                IndexGeneration(
                    id=g2,
                    workspace_id=workspace_id,
                    kb_id=kb_id,
                    config_fingerprint=fp_b.model_dump(mode="json"),
                    fingerprint_sha256=fp_b.fingerprint_sha256,
                    status=GenerationStatus.BUILDING,
                ),
            ]
        )
        await db.commit()

    authorized = AuthorizedScope(context=ctx, kb_ids=[kb_id], action=GrantLevel.MANAGE)
    active = ActiveScope(scope=authorized, active_version_ids=frozenset())
    switched: list[uuid.UUID] = []

    async def switch_embedding(workspace, config_id, tx):
        del workspace, tx
        switched.append(config_id)

    async def lock_active_scope(scope, tx):
        del scope, tx
        return active

    service = GenerationActivationService(
        lambda tx: tx,
        authz,
        _Validation(active),
        lock_active_scope,
        switch_embedding=switch_embedding,
    )
    yield SimpleNamespace(
        engine=engine,
        factory=factory,
        service=service,
        ctx=ctx,
        kb_id=kb_id,
        config_a=config_a,
        config_b=config_b,
        g1=g1,
        g2=g2,
        switched=switched,
    )
    await engine.dispose()


async def test_activate_and_rollback_switch_embedding_config_in_same_transaction(setup) -> None:
    async with setup.factory() as db:
        connection = await db.connection()
        activated = await setup.service.activate(setup.ctx, setup.kb_id, setup.g2, connection)
        await db.commit()
    assert activated.status is GenerationStatus.ACTIVE
    assert setup.switched == [setup.config_b]

    async with setup.factory() as db:
        connection = await db.connection()
        rolled = await setup.service.rollback(
            setup.ctx, setup.kb_id, setup.g1, "回滚到旧配置", connection
        )
        await db.commit()
    assert rolled.status is GenerationStatus.ACTIVE
    # 原配置随代次一起切回。
    assert setup.switched == [setup.config_b, setup.config_a]


async def test_missing_switch_support_keeps_old_refusal(setup) -> None:
    active = ActiveScope(
        scope=AuthorizedScope(context=setup.ctx, kb_ids=[setup.kb_id], action=GrantLevel.MANAGE),
        active_version_ids=frozenset(),
    )

    async def lock_active_scope(scope, tx):
        del scope, tx
        return active

    service = GenerationActivationService(
        lambda tx: tx,
        setup.service._authz,  # noqa: SLF001 - 复用同一 Fake
        _Validation(active),
        lock_active_scope,
    )
    async with setup.factory() as db:
        with pytest.raises(Exception, match="需要先接入模型配置的同步切换"):
            await service.activate(setup.ctx, setup.kb_id, setup.g2, await db.connection())
