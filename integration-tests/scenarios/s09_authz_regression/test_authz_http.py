"""HTTP authorization checks against the assembled FastAPI application.

真实应用（路由、Cookie 会话、CSRF、鉴权、知识库 / 文档 / 上传 / 检索 / 引用服务）+ 临时 SQLite。
权限模型：「管理员 / 用户」两角色 + 文档归属；一个账号只属一个工作区。

- 检索用例用固定的召回候选替换向量召回，其余（权限检查、候选过滤、原文读取）都是真实代码；
- 上传用例把队列换成只记录不执行的替身：只验证「谁能上传、任务记在谁名下」，
  入库流水线本身见 s02 / s03 的真实 PG 用例。
"""

from __future__ import annotations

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
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.knowledge import JobPayloadV1, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.ingestion.models import SourceBlob
from pyknora.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from pyknora.modules.retrieval.fusion import IndexHit, SourceKey
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.settings import Settings
from pyknora.shared.db.base import Base
from pyknora.shared.security.passwords import hash_password

PASSWORD = "test-password-for-s09"
# 环境变量兜底的 Embedding 配置：上传受理时自动建代次需要它。
EMBEDDING_MODEL = "mock-embedding-s09"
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
    local: SourceRef  # alice 上传到本地库的文档
    foreign: SourceRef  # 另一个工作区里的文档
    owner: uuid.UUID  # alice：USER，Local 文档的上传者
    other_user: uuid.UUID  # bob：USER，自己没有任何文档
    old_generation: uuid.UUID


class _CapturingQueue:
    """只记录投递、不执行。"""

    def __init__(self) -> None:
        self.payloads: list[JobPayloadV1] = []

    async def enqueue(self, payload: JobPayloadV1) -> None:
        self.payloads.append(payload)


class _FailingQueue:
    """模拟 broker 不可用：投递一律抛可重试的 QUEUE_UNAVAILABLE。"""

    async def enqueue(self, payload: JobPayloadV1) -> None:
        raise DomainError(
            ErrorCode.QUEUE_UNAVAILABLE,
            "任务队列暂不可用，请稍后重试。",
            retryable=True,
        )


def _source() -> SourceRef:
    return SourceRef(
        workspace_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )


def _env_embedding_config_id(workspace_id: uuid.UUID) -> uuid.UUID:
    """与环境变量兜底的 Embedding 配置 ID 保持一致（见 ModelConfigAdapter._from_env）。"""
    key = f"pyknora/env-model/{workspace_id}/EMBEDDING/{EMBEDDING_MODEL}"
    return uuid.uuid5(uuid.NAMESPACE_URL, key)


@pytest.fixture
async def http_env(tmp_path):
    app = create_app(
        Settings(
            _env_file=None,
            app_env="test",
            database_url=f"sqlite+aiosqlite:///{(tmp_path / 's09.db').as_posix()}",
            session_cookie_secure=False,
            ingest_queue="inline",
            embedding_provider="mock",
            embedding_model=EMBEDDING_MODEL,
        )
    )
    local, foreign = _source(), _source()
    administrator, owner, other_user, foreign_admin = [uuid.uuid4() for _ in range(4)]
    old_generation, active_generation = uuid.uuid4(), uuid.uuid4()
    password_hash = hash_password(PASSWORD)
    async with app.router.lifespan_context(app):
        async with app.state.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            # SQLite stores only the index columns used by the rollback SQL and the
            # pre-generation check against legacy index entries in this scenario.
            entries = Table(
                "search_entries",
                MetaData(),
                *(Column(field, Uuid(), nullable=False) for field in SourceKey._fields),
                Column("generation_id", Uuid(), nullable=False),
                Column("embedding_config_id", Uuid(), nullable=True),
            )
            await connection.run_sync(entries.create)

        async with app.state.session_factory.begin() as session:
            session.add_all(
                User(user_id=user_id, username=name, display_name=name, password_hash=password_hash)
                for user_id, name in (
                    (administrator, "administrator"),
                    (owner, "alice"),
                    (other_user, "bob"),
                    (foreign_admin, "foreign-admin"),
                )
            )
            for source, title, owner_id in (
                # 个人知识库：bob 拥有 local，foreign 归外工作区管理员。
                (local, "Local", other_user),
                (foreign, "Foreign", foreign_admin),
            ):
                session.add(Workspace(workspace_id=source.workspace_id, name=title))
                session.add(
                    KnowledgeBase(
                        kb_id=source.kb_id,
                        workspace_id=source.workspace_id,
                        owner_user_id=owner_id,
                        name=title,
                    )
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
                        owner_user_id=owner_id,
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
            # 一个账号只属一个工作区：A 是「管理员 + 两位用户」，B 只有它自己的管理员。
            for user_id, workspace_id, role in (
                (administrator, local.workspace_id, Role.WORKSPACE_ADMIN),
                (owner, local.workspace_id, Role.USER),
                (other_user, local.workspace_id, Role.USER),
                (foreign_admin, foreign.workspace_id, Role.WORKSPACE_ADMIN),
            ):
                session.add(
                    WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role.value)
                )
            fingerprint = ConfigFingerprint(
                chunk_size=50,
                chunk_overlap=10,
                # 与环境变量兜底的 Embedding 配置一致：之后往这个库上传才能复用生效代次。
                embedding_config_id=_env_embedding_config_id(local.workspace_id),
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
        yield HttpEnv(app, local, foreign, owner, other_user, old_generation)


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


def _upload_url(source: SourceRef, kb_id: uuid.UUID) -> str:
    return f"{_workspace(source)}/knowledge-bases/{kb_id}/documents/upload"


async def _search(client: AsyncClient, scope: SourceRef, *kb_ids: uuid.UUID):
    return await client.post(
        f"{_workspace(scope)}/retrieval/search",
        json={"query": "policy", "kb_ids": [str(kb) for kb in kb_ids]},
    )


async def _excerpt(client: AsyncClient, scope: SourceRef, source: SourceRef):
    return await client.post(
        f"{_workspace(scope)}/retrieval/excerpts", json=source.model_dump(mode="json")
    )


async def _upload(
    client: AsyncClient, url: str, headers: dict[str, str], content: bytes = b"Content"
):
    return await client.post(url, files={"file": ("policy.txt", content)}, headers=headers)


async def test_auth01_to_auth05_and_auth08_to_auth09_http(http_env, monkeypatch) -> None:
    local, foreign = http_env.local, http_env.foreign
    queue = _CapturingQueue()
    monkeypatch.setattr(http_env.app.state.container, "ingestion_queue", queue)
    async with (
        _client(http_env) as client,
        _client(http_env) as alice,
        _client(http_env) as admin,
    ):
        # AUTH-01：未登录 → 401
        assert (await client.get(f"{_workspace(local)}/knowledge-bases")).status_code == 401
        headers = await _login(client, "bob")
        # AUTH-03 / 04：别的工作区对本账号而言不可达——列表、详情、成员一律 403。
        for path in (
            f"{_workspace(foreign)}/knowledge-bases",
            f"{_workspace(foreign)}/knowledge-bases/{foreign.kb_id}",
            f"{_workspace(foreign)}/members",
        ):
            assert (await client.get(path)).status_code == 403
        # 知识库：别的工作区的 → 403（跨工作区）；不存在的 → 404。两条规则要分得开。
        assert (
            await client.get(f"{_workspace(local)}/knowledge-bases/{foreign.kb_id}")
        ).status_code == 403
        assert (
            await client.get(f"{_workspace(local)}/knowledge-bases/{uuid.uuid4()}")
        ).status_code == 404
        # 知识库列表全员可见；「我的工作区」只有自己那一个。
        listed = (await client.get(f"{_workspace(local)}/knowledge-bases")).json()
        assert [item["kb_id"] for item in listed] == [str(local.kb_id)]
        mine = (await client.get("/api/v1/workspaces")).json()["data"]["items"]
        assert [item["workspace_id"] for item in mine] == [str(local.workspace_id)]
        assert mine[0]["role"] == "USER"
        # AUTH-05：改库仅管理员——本库 403，别的工作区的库也 403。
        edit = {"name": "Should not change"}
        assert (
            await client.patch(f"{_kb(foreign)}", json=edit, headers=headers)
        ).status_code == 403
        assert (await client.patch(_kb(local), json=edit, headers=headers)).status_code == 403
        # AUTH-02：请求体里夹带角色字段无法变更权限（请求体严格校验，多余字段 422）。
        supplied_role = await client.patch(
            _kb(local), json=edit | {"role": "WORKSPACE_ADMIN"}, headers=headers
        )
        assert supplied_role.status_code == 422
        # AUTH-09：建库、删库、成员管理仅管理员。
        created = await client.post(
            f"{_workspace(local)}/knowledge-bases",
            json={"name": "Should not exist"},
            headers=headers,
        )
        assert created.status_code == 403
        delete = {"confirm": True}
        assert (
            await client.request("DELETE", _kb(local), params=delete, headers=headers)
        ).status_code == 403
        assert (await client.get(f"{_workspace(local)}/members")).status_code == 403
        assert (await client.get(_kb(local))).json()["name"] == "Local"

        # AUTH-08：普通用户可上传——往别的工作区的库上传是越权（403），往不存在的库上传是 404。
        denied_upload = await _upload(client, _upload_url(local, foreign.kb_id), headers)
        assert denied_upload.status_code == 403
        assert (await _upload(client, _upload_url(local, uuid.uuid4()), headers)).status_code == 404
        # 往本工作区的任意库上传：201，任务记在上传者名下。
        accepted = await _upload(client, _upload_url(local, local.kb_id), headers, b"Bob policy")
        assert accepted.status_code == 201, accepted.text
        body = accepted.json()
        assert body["job_status"] == "QUEUED" and body["verdict"] == "NEW"
        assert [payload.actor_id for payload in queue.payloads] == [http_env.other_user]
        assert str(queue.payloads[0].document_id) == body["document_id"]
        # 文档归上传者所有：bob 只看得到自己库里的文档（预置文档 + 本次上传）。
        documents = (await client.get(f"{_kb(local)}/documents")).json()
        assert {(item["title"], item["owner_user_id"]) for item in documents} == {
            ("Local", str(http_env.other_user)),
            ("policy.txt", str(http_env.other_user)),
        }
        # 任务对其他用户不可见（404）；管理员与发起者可见（GET 不需要 CSRF 头）。
        job = f"{_workspace(local)}/ingestion-jobs/{body['job_id']}"
        await _login(alice, "alice")
        assert (await alice.get(job)).status_code == 404
        assert (await client.get(job)).status_code == 200
        await _login(admin, "administrator")
        assert (await admin.get(job)).status_code == 200
        # 发起者不能借任务状态读取别人的文档；别人也不能读他上传的文档。
        assert (await alice.get(f"{_kb(local)}/documents/{body['document_id']}")).status_code == 404
        # 预置文档同样归库归属人 bob：发起者可读。
        assert (await client.get(f"{_kb(local)}/documents/{local.document_id}")).status_code == 200
        assert (await admin.get(f"{_kb(local)}/documents/{body['document_id']}")).status_code == 200


async def test_auth06_to_auth07_and_auth10_to_auth12_http(http_env, monkeypatch) -> None:
    local, foreign = http_env.local, http_env.foreign
    seen_scopes: list[frozenset] = []

    class TestRecall:
        def __init__(self, *_args, **_kwargs):
            pass

        async def __call__(self, scope, _query, _batch):
            seen_scopes.append(frozenset(scope.active_version_ids))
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
        _client(http_env) as alice,
        _client(http_env) as bob,
    ):
        admin_headers = await _login(admin, "administrator")
        alice_headers = await _login(alice, "alice")
        await _login(bob, "bob")

        # AUTH-06：检索范围 = 授权库 ∩ 本人的生效文档版本；其他候选一律被滤掉。
        result = await _search(bob, local, local.kb_id)
        assert result.status_code == 200
        assert [item["ref"] for item in result.json()["items"]] == [local.model_dump(mode="json")]
        assert seen_scopes == [frozenset({local.version_id})]
        # 一批里混进别的工作区的库：整批 403（跨工作区）；混进不存在的库才是 404。
        assert (await _search(bob, local, local.kb_id, foreign.kb_id)).status_code == 403
        assert (await _search(bob, local, local.kb_id, uuid.uuid4())).status_code == 404
        assert (await _search(bob, foreign, foreign.kb_id)).status_code == 403
        # 同工作区的另一位用户：无权访问他人的个人库（404），别人的切片不会进入候选。
        assert (await _search(alice, local, local.kb_id)).status_code == 404

        # AUTH-07：跨工作区引用 → 403；同工作区但不是本人的库 → 404。
        assert (await _excerpt(alice, local, foreign)).status_code == 403
        assert (await _excerpt(bob, local, local)).json()["text"] == "Local"
        assert (await _excerpt(alice, local, local)).status_code == 404

        # AUTH-10：移除成员后，同一个会话的搜索与引用请求立即 403。
        members = f"{_workspace(local)}/members/{http_env.owner}"
        removed = await admin.delete(members, headers=admin_headers)
        assert removed.status_code == 200 and removed.json()["data"]["enabled"] is False
        assert (await _search(alice, local, local.kb_id)).status_code == 403
        assert (await _excerpt(alice, local, foreign)).status_code == 403

        # AUTH-11：删除文档后，旧引用失效 → 410 VERSION_UNAVAILABLE（引用还在，内容已不在）。
        deleted = await admin.delete(
            f"{_kb(local)}/documents/{local.document_id}", headers=admin_headers
        )
        assert deleted.status_code == 200, deleted.text
        stale = await _excerpt(bob, local, local)
        assert stale.status_code == 410 and stale.json()["error"]["code"] == "VERSION_UNAVAILABLE"
        # 文档本身按不存在处理（404）。
        assert (await bob.get(f"{_kb(local)}/documents/{local.document_id}")).status_code == 404
        after_delete = await _search(bob, local, local.kb_id)
        assert after_delete.status_code == 200 and after_delete.json()["items"] == []

        # AUTH-12：普通用户不能回滚；管理员回滚后，已删除的文档与已移除的成员都不恢复。
        rollback = f"{_workspace(local)}/retrieval/generations/{http_env.old_generation}/rollback"
        rollback_body = {"reason": "Recheck retired index against current permissions"}
        assert (
            await alice.post(rollback, json=rollback_body, headers=alice_headers)
        ).status_code == 403
        restored = await admin.post(rollback, json=rollback_body, headers=admin_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == "ACTIVE"
        after_rollback = await _search(bob, local, local.kb_id)
        assert after_rollback.status_code == 200 and after_rollback.json()["items"] == []
        assert (await _excerpt(bob, local, local)).status_code == 410

        # AUTH-10（续）：恢复成员后立刻可以再次访问（仍受个人库归属约束）。
        access = f"{_workspace(local)}/members/{http_env.owner}/access"
        enabled = await admin.put(access, json={"enabled": True}, headers=admin_headers)
        assert enabled.status_code == 200 and enabled.json()["data"]["enabled"] is True
        assert (await _search(alice, local, local.kb_id)).status_code == 404


@pytest.mark.parametrize("member_name", ["alice", "bob"])
async def test_chat_model_is_switched_by_admins_only(http_env, member_name) -> None:
    workspace = _workspace(http_env.local)
    configs = f"{workspace}/model-configs"
    retrieval_settings = f"{workspace}/retrieval/settings"
    async with _client(http_env) as admin, _client(http_env) as member:
        admin_headers = await _login(admin, "administrator")
        member_headers = await _login(member, member_name)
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
        # 普通用户看得到可选项，但就绪状态里明确写着不能切换。
        options = (await member.get(f"{configs}/CHAT/options")).json()["data"]["items"]
        assert options == [
            {
                "model_config_id": selectable,
                "model_name": "test-model",
                "provider": "mock",
                "active": False,
            }
        ]
        readiness = (await member.get(f"{configs}/readiness")).json()["data"]
        assert readiness["can_manage_all"] is False and readiness["can_switch_chat"] is False
        # 切换工作区的 CHAT 模型会影响全体成员：仅管理员。
        switched = await member.post(f"{configs}/CHAT/switch/{selectable}", headers=member_headers)
        assert switched.status_code == 403
        assert (
            await admin.post(f"{configs}/CHAT/switch/{selectable}", headers=admin_headers)
        ).status_code == 200
        assert (await member.get(f"{configs}/CHAT/options")).json()["data"]["items"][0]["active"]
        for kind in ("EMBEDDING", "RERANK"):
            versions = f"{configs}/{kind}/versions"
            version = f"{versions}/{draft_ids[kind]}"
            requests = (
                ("POST", versions, MODEL_DRAFT),
                ("DELETE", version, None),
                ("POST", f"{version}/probe", None),
                ("POST", f"{version}/activation", None),
                ("POST", f"{configs}/CHAT/switch/{draft_ids[kind]}", None),
            )
            for method, url, payload in requests:
                assert (
                    await member.request(method, url, json=payload, headers=member_headers)
                ).status_code == 403
            assert (await member.get(versions)).status_code == 403
            assert (await admin.get(version)).json()["data"]["status"] == "DRAFT"
        settings_before = (await admin.get(retrieval_settings)).json()
        denied_settings = await member.put(
            retrieval_settings, json={"top_k": 17, "min_score": 0.5}, headers=member_headers
        )
        assert denied_settings.status_code == 403
        assert (await admin.get(retrieval_settings)).json() == settings_before


async def test_upload_new_version_http_and_history_dedupe(http_env, monkeypatch) -> None:
    """显式 document_id 覆盖：生新版本；他人 404；管理员代传归属不变；重传历史版本不再入队。"""
    local = http_env.local
    queue = _CapturingQueue()
    monkeypatch.setattr(http_env.app.state.container, "ingestion_queue", queue)
    url = _upload_url(local, local.kb_id)
    v2_content = b"Local policy content v2"

    async with (
        _client(http_env) as bob,
        _client(http_env) as alice,
        _client(http_env) as admin,
    ):
        bob_headers = await _login(bob, "bob")
        uploaded = await bob.post(
            url,
            files={"file": ("local_v2.txt", v2_content, "text/plain")},
            data={"document_id": str(local.document_id)},
            headers=bob_headers,
        )
        assert uploaded.status_code == 201, uploaded.text
        body = uploaded.json()
        assert body["document_id"] == str(local.document_id)
        assert body["verdict"] == "CHANGED"
        assert body["version_no"] == 2 and body["is_new_version"] is True
        assert len(queue.payloads) == 1

        # 模拟该版本已入库但未生效（被更新版本取代）：重传同内容应幂等跳过，不再建任务。
        async with http_env.app.state.session_factory.begin() as session:
            version = await session.get(DocumentVersion, uuid.UUID(body["version_id"]))
            assert version is not None
            version.status = "READY"
        reopened = await bob.post(
            url,
            files={"file": ("local_v2_again.txt", v2_content, "text/plain")},
            data={"document_id": str(local.document_id)},
            headers=bob_headers,
        )
        assert reopened.status_code == 200, reopened.text
        reopened_body = reopened.json()
        assert reopened_body["job_status"] == "SKIPPED"
        assert reopened_body["verdict"] == "UNCHANGED"
        assert reopened_body["version_no"] == 2 and reopened_body["is_new_version"] is False
        assert len(queue.payloads) == 1

        # 同工作区非归属人不能给他人文档传新版本。
        alice_headers = await _login(alice, "alice")
        denied = await alice.post(
            url,
            files={"file": ("hijack.txt", b"hijack", "text/plain")},
            data={"document_id": str(local.document_id)},
            headers=alice_headers,
        )
        assert denied.status_code == 404, denied.text

        # 管理员可代传新版本，文档归属保持不变。
        admin_headers = await _login(admin, "administrator")
        delegated = await admin.post(
            url,
            files={"file": ("admin_v3.txt", b"admin content v3", "text/plain")},
            data={"document_id": str(local.document_id)},
            headers=admin_headers,
        )
        assert delegated.status_code == 201, delegated.text
        assert delegated.json()["version_no"] == 3
        doc = (await admin.get(f"{_kb(local)}/documents/{local.document_id}")).json()
        assert doc["owner_user_id"] == str(http_env.other_user)


async def test_queue_failure_marks_version_failed(http_env, monkeypatch) -> None:
    """投递失败：任务与版本都应置 FAILED，旧生效版本保持不变。"""
    local = http_env.local
    monkeypatch.setattr(http_env.app.state.container, "ingestion_queue", _FailingQueue())
    async with _client(http_env) as bob:
        headers = await _login(bob, "bob")
        response = await bob.post(
            _upload_url(local, local.kb_id),
            files={"file": ("queue_down.txt", b"queue down", "text/plain")},
            data={"document_id": str(local.document_id)},
            headers=headers,
        )
        assert response.status_code == 503, response.text
        versions = (await bob.get(f"{_kb(local)}/documents/{local.document_id}/versions")).json()
        status_by_no = {item["version_no"]: item["status"] for item in versions}
        assert status_by_no == {1: "READY", 2: "FAILED"}
        doc = (await bob.get(f"{_kb(local)}/documents/{local.document_id}")).json()
        assert doc["active_version_id"] == str(local.version_id)
