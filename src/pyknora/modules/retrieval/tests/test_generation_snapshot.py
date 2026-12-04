"""G2 校验样本来自当前生效代次，且按生效版本过滤。"""

from __future__ import annotations

import json
import uuid
from unittest import IsolatedAsyncioTestCase

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import create_async_engine

from pyknora.contracts.enums import ActorType, GenerationStatus, GrantLevel, Role
from pyknora.contracts.identity import AuthContext, AuthorizedScope
from pyknora.contracts.knowledge import ActiveScope
from pyknora.contracts.retrieval import ConfigFingerprint, GenerationRef
from pyknora.modules.retrieval.generation_snapshot import snapshot_from_active
from pyknora.modules.retrieval.models import IndexGeneration


class GenerationSnapshotTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        self.workspace = uuid.uuid4()
        self.kb = uuid.uuid4()
        self.generation = uuid.uuid4()
        self.version = uuid.uuid4()
        self.embedding_config = uuid.uuid4()
        async with self.engine.begin() as connection:
            await connection.run_sync(IndexGeneration.__table__.create)
            await connection.exec_driver_sql(
                "CREATE TABLE search_entries ("
                "workspace_id TEXT NOT NULL, kb_id TEXT NOT NULL, document_id TEXT NOT NULL, "
                "version_id TEXT NOT NULL, chunk_id TEXT NOT NULL, generation_id TEXT, "
                "embedding_config_id TEXT NOT NULL, dimension INTEGER NOT NULL, "
                "embedding TEXT NOT NULL, keyword_terms TEXT NOT NULL)"
            )
            await connection.execute(
                insert(IndexGeneration).values(
                    id=self.generation,
                    workspace_id=self.workspace,
                    kb_id=self.kb,
                    config_fingerprint={},
                    fingerprint_sha256="a" * 64,
                    status=GenerationStatus.ACTIVE,
                )
            )
            await connection.exec_driver_sql(
                "INSERT INTO search_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.workspace.hex,
                    self.kb.hex,
                    uuid.uuid4().hex,
                    self.version.hex,
                    uuid.uuid4().hex,
                    self.generation.hex,
                    self.embedding_config.hex,
                    2,
                    json.dumps([0.8, 0.6]),
                    json.dumps(["差旅"]),
                ),
            )

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()

    async def test_builds_expected_sources_and_samples(self) -> None:
        ctx = AuthContext(
            request_id=uuid.uuid4(),
            actor_type=ActorType.USER,
            actor_id=uuid.uuid4(),
            workspace_id=self.workspace,
            role=Role.WORKSPACE_ADMIN,
        )
        authorized = AuthorizedScope(context=ctx, kb_ids=[self.kb], action=GrantLevel.READ)
        active = ActiveScope(scope=authorized, active_version_ids=frozenset({self.version}))
        fingerprint = ConfigFingerprint(
            chunk_size=10,
            chunk_overlap=2,
            embedding_config_id=self.embedding_config,
            preprocessing_version="v2",
            fingerprint_sha256="b" * 64,
        )
        ref = GenerationRef(workspace_id=self.workspace, kb_id=self.kb, generation_id=uuid.uuid4())
        async with self.engine.begin() as connection:
            snapshot = await snapshot_from_active(connection, ref, fingerprint, active, None)
        self.assertEqual(len(snapshot.expected_sources), 1)
        self.assertEqual(len(snapshot.samples), 1)
        sample = snapshot.samples[0]
        self.assertEqual(sample.batch.model_config_id, self.embedding_config)
        self.assertEqual(sample.keyword_tokens, ("差旅",))

    async def test_stale_version_is_excluded(self) -> None:
        ctx = AuthContext(
            request_id=uuid.uuid4(),
            actor_type=ActorType.USER,
            actor_id=uuid.uuid4(),
            workspace_id=self.workspace,
            role=Role.WORKSPACE_ADMIN,
        )
        authorized = AuthorizedScope(context=ctx, kb_ids=[self.kb], action=GrantLevel.READ)
        active = ActiveScope(scope=authorized, active_version_ids=frozenset({uuid.uuid4()}))
        fingerprint = ConfigFingerprint(
            chunk_size=10,
            chunk_overlap=2,
            embedding_config_id=self.embedding_config,
            preprocessing_version="v2",
            fingerprint_sha256="b" * 64,
        )
        ref = GenerationRef(workspace_id=self.workspace, kb_id=self.kb, generation_id=uuid.uuid4())
        async with self.engine.begin() as connection:
            snapshot = await snapshot_from_active(connection, ref, fingerprint, active, None)
        self.assertEqual(snapshot.expected_sources, frozenset())
