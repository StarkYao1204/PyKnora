"""S5 真实 PG 验收：删除文档 / 知识库后的后台清理（D7）。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=…/pyknora_test \
      uv run --frozen pytest integration-tests/scenarios/s05_cleanup -v
"""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid

import httpx
import pytest
import uvicorn
from sqlalchemy import select, text

from pyknora.app.main import create_app
from pyknora.contracts.enums import ActorType, JobStatus, JobType
from pyknora.contracts.knowledge import JobPayloadV1
from pyknora.devtools.mocks.embeddings import create_mock_embeddings_app
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.ingestion.models import IngestJob
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.shared.security.passwords import hash_password

pytestmark = pytest.mark.skipif(
    os.environ.get("PYKNORA_PG_INTEGRATION") != "1",
    reason="需要真实 PG 与已执行的 alembic upgrade head",
)

DATABASE_URL = os.environ.get(
    "PYKNORA_TEST_DATABASE_URL",
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora",
)
ADMIN_PASS = "AdminPass-2026!"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_mock_embedding(port: int) -> tuple[uvicorn.Server, threading.Thread]:
    config = uvicorn.Config(
        create_mock_embeddings_app(), host="127.0.0.1", port=port, log_level="error"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread


def _client_ip() -> tuple[str, int]:
    tag = uuid.uuid4().hex
    return (
        f"10.{int(tag[0:2], 16)}.{int(tag[2:4], 16)}.{int(tag[4:6], 16)}",
        54321,
    )


class Env:
    def __init__(self) -> None:
        self.port = _free_port()
        self.server, self.thread = _start_mock_embedding(self.port)
        self.ws = uuid.uuid4()
        self.admin_id = uuid.uuid4()
        self.tag = self.ws.hex[:8]
        self.admin_name = f"s5_admin_{self.tag}"
        self.settings = Settings(
            app_env="development",
            database_url=DATABASE_URL,
            session_cookie_name="pyknora_session",
            csrf_cookie_name="pyknora_csrf",
            session_cookie_secure=False,
            master_key="s5-test-master-key",
            chat_provider="mock",
            chat_model="mock-chat-s5",
            embedding_provider="mock",
            embedding_model="mock-embedding-s5",
            embedding_dimension=768,
            ingest_queue="inline",
        )
        self.app = create_app(self.settings)

    async def seed(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            db.add(
                User(
                    user_id=self.admin_id,
                    username=self.admin_name,
                    password_hash=hash_password(ADMIN_PASS),
                    display_name="S5 Admin",
                )
            )
            db.add(Workspace(workspace_id=self.ws, name=f"S5-{self.tag}"))
            db.add(
                WorkspaceMember(workspace_id=self.ws, user_id=self.admin_id, role="WORKSPACE_ADMIN")
            )

    async def cleanup(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            for tbl in (
                "qa_messages",
                "qa_conversations",
                "audit_events",
                "runs",
                "search_entries",
                "generation_migrations",
                "index_generations",
                "job_attempts",
                "ingest_jobs",
                "source_blobs",
                "sources",
                "document_chunks",
                "document_versions",
                "documents",
                "knowledge_bases",
                "model_configs",
                "workspace_members",
                "workspaces",
            ):
                if tbl in {"document_versions", "sources", "document_chunks", "source_blobs"}:
                    column = (
                        "document_id"
                        if tbl
                        in {"document_versions", "sources", "document_chunks", "source_blobs"}
                        else "workspace_id"
                    )
                    await db.execute(
                        text(
                            f"DELETE FROM {tbl} WHERE {column} IN "
                            "(SELECT document_id FROM documents WHERE workspace_id = :ws)"
                        ),
                        {"ws": self.ws},
                    )
                    continue
                if tbl == "search_entries":
                    await db.execute(
                        text("DELETE FROM search_entries WHERE workspace_id = :ws"), {"ws": self.ws}
                    )
                    continue
                await db.execute(
                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                )
            await db.execute(
                text(
                    "DELETE FROM auth_sessions WHERE user_id IN "
                    "(SELECT user_id FROM users WHERE username LIKE :p)"
                ),
                {"p": f"s5_%{self.tag}%"},
            )
            await db.execute(
                text("DELETE FROM users WHERE username LIKE :p"), {"p": f"s5_%{self.tag}%"}
            )

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=3)


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


async def _create_kb(client, ws, headers, name: str, *, owner: str | None = None) -> str:
    body = {"name": name, "description": "S5"}
    if owner is not None:
        body["owner_user_id"] = owner
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases",
        json=body,
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["kb_id"]


async def _upload(client, ws, kb, headers, filename: str, content: str) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
        files={"file": (filename, content.encode(), "text/plain")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _count(factory, table: str, ws: uuid.UUID, column: str, value: uuid.UUID) -> int:
    async with factory() as db:
        result = await db.execute(
            text(f"SELECT count(*) FROM {table} WHERE workspace_id = :ws AND {column} = :value"),
            {"ws": ws, "value": value},
        )
        return result.scalar_one()


async def _job(factory, job_id: uuid.UUID) -> IngestJob | None:
    async with factory() as db:
        return (
            await db.execute(select(IngestJob).where(IngestJob.job_id == job_id))
        ).scalar_one_or_none()


async def _enqueue_cleanup(
    env: Env, *, job_type: JobType, kb_id: uuid.UUID, document_id: uuid.UUID | None
) -> JobPayloadV1:
    """手工登记一条 QUEUED 清理任务，模拟重复执行 / 误投递。"""
    job_id = uuid.uuid4()
    payload = JobPayloadV1(
        job_type=job_type,
        workspace_id=env.ws,
        job_id=job_id,
        request_id=uuid.uuid4(),
        actor_id=env.admin_id,
        actor_type=ActorType.USER,
        expected_attempt_no=1,
        target_id=document_id or kb_id,
        kb_id=kb_id,
        document_id=document_id,
    )
    async with session_scope(env.app.state.container.session_factory) as db:
        db.add(
            IngestJob(
                job_id=job_id,
                workspace_id=env.ws,
                kb_id=kb_id,
                job_type=job_type.value,
                status=JobStatus.QUEUED.value,
                expected_attempt_no=1,
                idempotency_key=f"s5:{job_id}",
                payload=payload.model_dump(mode="json"),
                target_id=payload.target_id,
            )
        )
    return payload


async def test_delete_document_and_kb_reclaims_storage_idempotently() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            container = env.app.state.container
            factory = container.session_factory
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S5库-{env.tag}")
                # 一个成员只能有一个个人库：对照库归属另一个成员（用户名带 s5_ 前缀，随清理一起删）。
                r_other = await client.post(
                    f"/api/v1/workspaces/{env.ws}/members/create-user",
                    json={
                        "username": f"s5_other_{env.tag}",
                        "display_name": "S5 Other",
                        "password": ADMIN_PASS,
                        "role": "USER",
                    },
                    headers=headers,
                )
                assert r_other.status_code == 201, r_other.text
                other_kb = await _create_kb(
                    client,
                    env.ws,
                    headers,
                    f"S5对照库-{env.tag}",
                    owner=r_other.json()["data"]["user"]["user_id"],
                )
                dropped = await _upload(
                    client,
                    env.ws,
                    kb,
                    headers,
                    "drop.txt",
                    "待删除文档 S5-DROP-01，内容是住宿标准。",
                )
                kept = await _upload(
                    client, env.ws, kb, headers, "keep.txt", "保留文档 S5-KEEP-02，内容是餐补标准。"
                )
                untouched = await _upload(
                    client,
                    env.ws,
                    other_kb,
                    headers,
                    "other.txt",
                    "对照文档 S5-OTHER-03，不应被清理。",
                )

                tables = ("search_entries", "document_chunks", "source_blobs")
                for table in tables:
                    assert (
                        await _count(factory, table, env.ws, "document_id", dropped["document_id"])
                        > 0
                    ), table
                    assert (
                        await _count(factory, table, env.ws, "document_id", kept["document_id"]) > 0
                    ), table

                # 1. 删除文档：接口返回即不可见；清理任务已执行，三类数据清空。
                deleted = await client.delete(
                    f"/api/v1/workspaces/{env.ws}/knowledge-bases/{kb}/documents/"
                    f"{dropped['document_id']}",
                    headers=headers,
                )
                assert deleted.status_code == 200, deleted.text
                for table in tables:
                    assert (
                        await _count(factory, table, env.ws, "document_id", dropped["document_id"])
                        == 0
                    ), table
                    # 同库未删除的文档与另一库文档均原样保留。
                    assert (
                        await _count(factory, table, env.ws, "document_id", kept["document_id"]) > 0
                    ), table
                    assert (
                        await _count(
                            factory, table, env.ws, "document_id", untouched["document_id"]
                        )
                        > 0
                    ), table

                # 2. 文档行保留为墓碑，清理任务 SUCCEEDED。
                async with factory() as db:
                    tomb = await db.execute(
                        text(
                            "SELECT deleted_at FROM documents WHERE document_id = :doc AND "
                            "workspace_id = :ws"
                        ),
                        {"doc": dropped["document_id"], "ws": env.ws},
                    )
                    assert tomb.scalar_one() is not None
                    job = (
                        await db.execute(
                            select(IngestJob).where(
                                IngestJob.workspace_id == env.ws,
                                IngestJob.job_type == JobType.CLEANUP_DOCUMENT.value,
                            )
                        )
                    ).scalar_one()
                    assert job.status == JobStatus.SUCCEEDED.value
                    assert job.target_id == uuid.UUID(dropped["document_id"])

                # 3. 重复执行 / 误投递到未删除文档：成功且删 0 行，保留数据不动。
                replay = await _enqueue_cleanup(
                    env,
                    job_type=JobType.CLEANUP_DOCUMENT,
                    kb_id=kb,
                    document_id=kept["document_id"],
                )
                outcome = await container.ingestion.run(replay)
                assert outcome.status is JobStatus.SUCCEEDED
                assert outcome.written == 0
                for table in tables:
                    assert (
                        await _count(factory, table, env.ws, "document_id", kept["document_id"]) > 0
                    ), table

                # 4. 删除非空知识库：该库全部文档的索引 / 切片 / 原件清空，另一库不受影响。
                response = await client.delete(
                    f"/api/v1/workspaces/{env.ws}/knowledge-bases/{kb}",
                    params={"confirm": True},
                    headers=headers,
                )
                assert response.status_code == 200, response.text
                for table in tables:
                    for document in (dropped, kept):
                        assert (
                            await _count(
                                factory, table, env.ws, "document_id", document["document_id"]
                            )
                            == 0
                        ), (table, document["document_id"])
                    assert (
                        await _count(
                            factory, table, env.ws, "document_id", untouched["document_id"]
                        )
                        > 0
                    ), table

                # 5. 库级清理任务 SUCCEEDED；再次执行 0 行且不报错。
                async with factory() as db:
                    cleanup_job = (
                        await db.execute(
                            select(IngestJob).where(
                                IngestJob.workspace_id == env.ws,
                                IngestJob.job_type == JobType.CLEANUP_KB.value,
                            )
                        )
                    ).scalar_one()
                    assert cleanup_job.status == JobStatus.SUCCEEDED.value
                    assert cleanup_job.target_id == uuid.UUID(kb)
                replay_kb = await _enqueue_cleanup(
                    env, job_type=JobType.CLEANUP_KB, kb_id=uuid.UUID(kb), document_id=None
                )
                again = await container.ingestion.run(replay_kb)
                assert again.status is JobStatus.SUCCEEDED
                assert again.written == 0
                for table in tables:
                    assert (
                        await _count(
                            factory, table, env.ws, "document_id", untouched["document_id"]
                        )
                        > 0
                    ), table
    finally:
        await env.cleanup()
        env.close()
