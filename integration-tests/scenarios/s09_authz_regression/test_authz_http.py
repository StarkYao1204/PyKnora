"""HTTP authorization checks against the assembled FastAPI application."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Column, MetaData, Table, Uuid

from pyknora.app import container as app_container
from pyknora.app.main import create_app
from pyknora.contracts.enums import GenerationStatus, Role
from pyknora.contracts.knowledge import SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import KbAccess, Workspace, WorkspaceMember
from pyknora.modules.ingestion.models import SourceBlob
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.settings import Settings
from pyknora.shared.db.base import Base
from pyknora.shared.security.passwords import hash_password

PASSWORD = "test-password-for-s09"
MODEL_DRAFT = {
    "provider": "mock",
    "endpoint": "https://models.example.invalid/v1",
    "model_name": "test-model",
    "api_key": "only-for-tests",
    "timeout_ms": 1000,
}


@dataclass(frozen=True)
class HttpEnv:
    app: object
    local: SourceRef
    foreign: SourceRef
    contributor: uuid.UUID
    old_generation: uuid.UUID


def _source() -> SourceRef:
    return SourceRef(
        workspace_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )


@pytest.fixture
async def http_env(tmp_path):
    app = create_app(
        Settings(
            _env_file=None,
            app_env="test",
            database_url=f"sqlite+aiosqlite:///{(tmp_path / 's09.db').as_posix()}",
            session_cookie_secure=False,
        )
    )
    local, foreign = _source(), _source()
    administrator, contributor, reader = [uuid.uuid4() for _ in range(3)]
    old_generation, active_generation = uuid.uuid4(), uuid.uuid4()
    password_hash = hash_password(PASSWORD)
    async with app.router.lifespan_context(app):
        async with app.state.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            # SQLite stores only the index columns used by the rollback SQL in this scenario.
            entries = Table(
                "search_entries",
                MetaData(),
                *(Column(field, Uuid(), nullable=False) for field in SourceKey._fields),
                Column("generation_id", Uuid(), nullable=False),
            )
            await connection.run_sync(entries.create)

        async with app.state.session_factory.begin() as session:
            session.add_all(
                User(user_id=user_id, username=name, display_name=name, password_hash=password_hash)
                for user_id, name in (
                    (administrator, "administrator"),
                    (contributor, "contributor"),
                    (reader, "reader"),
                )
            )
            for source, title in ((local, "Local"), (foreign, "Foreign")):
                session.add(Workspace(workspace_id=source.workspace_id, name=title))
                session.add(
                    KnowledgeBase(kb_id=source.kb_id, workspace_id=source.workspace_id, name=title)
                )
                refs = source.model_dump(exclude={"chunk_id"})
                session.add(
                    Document(
                        workspace_id=source.workspace_id,
                        kb_id=source.kb_id,
                        document_id=source.document_id,
                        title=title,
                        source_type="upload",
                        active_version_id=source.version_id,
                    )
                )
                session.add(SourceBlob(**refs, content=title.encode(), content_sha256="a" * 64))
            await session.flush()
            for source in (local, foreign):
                session.add(
                    DocumentVersion(
                        document_id=source.document_id,
                        version_id=source.version_id,
                        version_no=1,
                        status="READY",
                        content_sha256="a" * 64,
                    )
                )
            for user_id, role in (
                (administrator, Role.WORKSPACE_ADMIN),
                (contributor, Role.CONTRIBUTOR),
                (reader, Role.KNOWLEDGE_USER),
            ):
                session.add(
                    WorkspaceMember(
                        workspace_id=local.workspace_id, user_id=user_id, role=role.value
                    )
                )
            for user_id in (contributor, reader):
                session.add(
                    KbAccess(
                        workspace_id=local.workspace_id,
                        kb_id=local.kb_id,
                        user_id=user_id,
                        level="WRITE",
                    )
                )
            fingerprint = ConfigFingerprint(
                chunk_size=50,
                chunk_overlap=10,
                embedding_config_id=uuid.uuid4(),
                preprocessing_version="v1",
                fingerprint_sha256="b" * 64,
            )
            for generation_id, status in (
                (old_generation, GenerationStatus.RETIRED),
                (active_generation, GenerationStatus.ACTIVE),
            ):
                session.add(
                    IndexGeneration(
                        id=generation_id,
                        workspace_id=local.workspace_id,
                        kb_id=local.kb_id,
                        status=status,
                        config_fingerprint=fingerprint.model_dump(mode="json"),
                        fingerprint_sha256=fingerprint.fingerprint_sha256,
                        activated_at=datetime.now(UTC),
                    )
                )
            await session.execute(
                entries.insert(),
                [
                    local.model_dump() | {"generation_id": old_generation},
                    local.model_dump() | {"generation_id": active_generation},
                ],
            )
        yield HttpEnv(app, local, foreign, contributor, old_generation)


def _client(env: HttpEnv) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=env.app), base_url="http://testserver")


async def _login(client: AsyncClient, username: str) -> dict[str, str]:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
    logged_in = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert logged_in.status_code == 200
    return {"X-CSRF-Token": logged_in.json()["data"]["csrf_token"]}


def _workspace(source: SourceRef) -> str:
    return f"/api/v1/workspaces/{source.workspace_id}"


def _kb(source: SourceRef) -> str:
    return f"{_workspace(source)}/knowledge-bases/{source.kb_id}"


async def _search(client: AsyncClient, scope: SourceRef, *kb_ids: uuid.UUID):
    return await client.post(
        f"{_workspace(scope)}/retrieval/search",
        json={"query": "policy", "kb_ids": [str(kb) for kb in kb_ids]},
    )


async def _excerpt(client: AsyncClient, scope: SourceRef, source: SourceRef):
    return await client.post(
        f"{_workspace(scope)}/retrieval/excerpts", json=source.model_dump(mode="json")
    )


async def test_auth01_to_auth05_and_auth08_to_auth09_http(http_env) -> None:
    local, foreign = http_env.local, http_env.foreign
    async with _client(http_env) as client:
        assert (await client.get(f"{_workspace(local)}/knowledge-bases")).status_code == 401
        headers = await _login(client, "reader")
        for path in (f"{_workspace(foreign)}/knowledge-bases", _kb(foreign)):
            assert (await client.get(path)).status_code == 403
        assert (
            await client.get(f"{_workspace(local)}/knowledge-bases/{foreign.kb_id}")
        ).status_code == 404
        assert (await client.get(f"{_workspace(local)}/knowledge-bases")).json()[0]["kb_id"] == str(
            local.kb_id
        )
        edit = {"name": "Should not change"}
        assert (await client.patch(_kb(foreign), json=edit, headers=headers)).status_code == 403
        assert (await client.patch(_kb(local), json=edit, headers=headers)).status_code == 403
        supplied_role = await client.patch(
            _kb(local),
            json=edit | {"role": "WORKSPACE_ADMIN"},
            headers=headers,
        )
        assert supplied_role.status_code == 422
        denied_upload = await client.post(
            f"{_kb(local)}/documents/upload",
            files={"file": ("policy.txt", b"Content")},
            headers=headers,
        )
        assert denied_upload.status_code == 403
        headers = await _login(client, "contributor")
        assert (await client.delete(_kb(local), headers=headers)).status_code == 403
        assert (await client.get(_kb(local))).json()["name"] == "Local"


async def test_auth06_to_auth07_and_auth10_to_auth12_http(http_env, monkeypatch) -> None:
    local, foreign = http_env.local, http_env.foreign

    class TestRecall:
        def __init__(self, *_args, **_kwargs):
            pass

        async def __call__(self, scope, _query, _batch):
            assert scope.active_version_ids == {local.version_id}
            return [
                IndexHit(SourceKey(**foreign.model_dump()), "keyword", 1.0),
                IndexHit(SourceKey(**local.model_dump()), "keyword", 0.8),
            ]

    monkeypatch.setattr(app_container, "PostgresRecall", TestRecall)
    monkeypatch.setattr(
        http_env.app.state.container,
        "embedding_provider",
        SimpleNamespace(
            embed_texts=AsyncMock(
                return_value=EmbeddingBatch(
                    model_config_id=uuid.uuid4(),
                    dimension=2,
                    vectors=[[1.0, 0.0]],
                )
            )
        ),
    )

    async with (
        _client(http_env) as admin,
        _client(http_env) as reader,
        _client(http_env) as contributor,
    ):
        admin_headers = await _login(admin, "administrator")
        await _login(reader, "reader")
        contributor_headers = await _login(contributor, "contributor")
        result = await _search(reader, local, local.kb_id)
        assert result.status_code == 200
        assert [item["ref"] for item in result.json()["items"]] == [local.model_dump(mode="json")]
        assert (await _search(reader, local, local.kb_id, foreign.kb_id)).status_code == 403
        assert (await _excerpt(reader, local, foreign)).status_code == 403
        assert (await _excerpt(reader, local, local)).json()["text"] == "Local"
        assert (await _excerpt(contributor, local, local)).status_code == 200

        revoked = await admin.delete(
            f"{_kb(local)}/grants/{http_env.contributor}", headers=admin_headers
        )
        assert revoked.status_code == 200
        assert (await _search(contributor, local, local.kb_id)).status_code == 403
        assert (await _excerpt(contributor, local, local)).status_code == 403

        deleted = await admin.delete(
            f"{_kb(local)}/documents/{local.document_id}", headers=admin_headers
        )
        assert deleted.status_code == 200
        after_delete = await _excerpt(reader, local, local)
        assert after_delete.status_code in {404, 410}

        rollback = f"{_workspace(local)}/retrieval/generations/{http_env.old_generation}/rollback"
        body = {"reason": "Recheck retired index against current permissions"}
        assert (
            await contributor.post(rollback, json=body, headers=contributor_headers)
        ).status_code == 403
        restored = await admin.post(rollback, json=body, headers=admin_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == "ACTIVE"
        after_rollback = await _search(reader, local, local.kb_id)
        assert after_rollback.status_code == 200 and after_rollback.json()["items"] == []
        assert (await _excerpt(reader, local, local)).status_code in {404, 410}
        assert (await _search(contributor, local, local.kb_id)).status_code == 403
        assert (await _excerpt(contributor, local, local)).status_code == 403


@pytest.mark.parametrize("role", ["reader", "contributor"])
async def test_only_chat_selection_is_available_to_non_admins(http_env, role) -> None:
    workspace = _workspace(http_env.local)
    configs = f"{workspace}/model-configs"
    retrieval_settings = f"{workspace}/retrieval/settings"
    async with _client(http_env) as admin, _client(http_env) as member:
        admin_headers = await _login(admin, "administrator")
        member_headers = await _login(member, role)
        draft_ids = {}
        for kind in ("CHAT", "EMBEDDING", "RERANK"):
            created = await admin.post(
                f"{configs}/{kind}/versions", json=MODEL_DRAFT, headers=admin_headers
            )
            assert created.status_code == 201
            draft_ids[kind] = created.json()["data"]["model_config_id"]
        selectable = draft_ids["CHAT"]
        assert (await member.get(f"{configs}/CHAT/options")).json()["data"]["items"] == []
        assert (
            await admin.post(f"{configs}/CHAT/versions/{selectable}/probe", headers=admin_headers)
        ).status_code == 200
        options = (await member.get(f"{configs}/CHAT/options")).json()["data"]["items"]
        assert options == [
            {
                "model_config_id": selectable,
                "model_name": "test-model",
                "provider": "mock",
                "active": False,
            }
        ]
        switched = await member.post(f"{configs}/CHAT/switch/{selectable}", headers=member_headers)
        assert switched.status_code == 200 and switched.json()["data"]["status"] == "ACTIVE"
        assert (await member.get(f"{configs}/CHAT/options")).json()["data"]["items"][0]["active"]
        for kind in ("EMBEDDING", "RERANK"):
            versions = f"{configs}/{kind}/versions"
            version = f"{versions}/{draft_ids[kind]}"
            requests = (
                ("POST", versions, MODEL_DRAFT),
                ("DELETE", version, None),
                ("POST", f"{version}/probe", None),
                ("POST", f"{version}/activation", None),
            )
            for method, url, payload in requests:
                assert (
                    await member.request(method, url, json=payload, headers=member_headers)
                ).status_code == 403
            assert (await member.get(versions)).status_code == 403
            assert (
                await member.post(
                    f"{configs}/CHAT/switch/{draft_ids[kind]}", headers=member_headers
                )
            ).status_code == 404
            assert (await admin.get(version)).json()["data"]["status"] == "DRAFT"
        settings_before = (await admin.get(retrieval_settings)).json()
        denied_settings = await member.put(
            retrieval_settings, json={"top_k": 17, "min_score": 0.5}, headers=member_headers
        )
        assert denied_settings.status_code == 403
        assert (await admin.get(retrieval_settings)).json() == settings_before
