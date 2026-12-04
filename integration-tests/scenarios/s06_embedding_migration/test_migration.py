"""S6 真实 PG 验收：换 Embedding 配置的索引迁移（D8）。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=…/pyknora_test \
      uv run --frozen pytest integration-tests/scenarios/s06_embedding_migration -v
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
from pyknora.devtools.mocks.embeddings import create_mock_embeddings_app
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.models.config.crypto import encrypt_api_key
from pyknora.modules.models.config.models import ModelConfig
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.shared.security.envelope import derive_master_key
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
        self.admin_name = f"s6_admin_{self.tag}"
        self.config_a = uuid.uuid4()
        self.config_b = uuid.uuid4()
        self.settings = Settings(
            app_env="development",
            database_url=DATABASE_URL,
            session_cookie_name="pyknora_session",
            csrf_cookie_name="pyknora_csrf",
            session_cookie_secure=False,
            master_key="s6-test-master-key",
            chat_provider="mock",
            chat_model="mock-chat-s6",
            embedding_provider="mock",
            embedding_model="mock-embedding-s6",
            embedding_dimension=8,
            ingest_queue="inline",
        )
        self.app = create_app(self.settings)

    def _config_row(self, config_id: uuid.UUID, *, version: int, dimension: int, status: str):
        master_key = derive_master_key(self.settings.master_key)
        ciphertext, masked = encrypt_api_key(
            "sk-s6-test", master_key, self.settings.master_key_version
        )
        return ModelConfig(
            model_config_id=config_id,
            workspace_id=self.ws,
            model_type="EMBEDDING",
            config_version=version,
            provider="mock",
            endpoint=f"mock://embedding-{version}",
            model_name=f"mock-embedding-{version}",
            api_key_ciphertext=ciphertext,
            api_key_masked=masked,
            key_version=self.settings.master_key_version,
            timeout_ms=1000,
            status=status,
            probe_result={
                "ok": True,
                "latency_ms": 1,
                "checked_at": "2026-12-04T00:00:00+00:00",
                "embedding_dimension": dimension,
            },
        )

    async def seed(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            db.add(
                User(
                    user_id=self.admin_id,
                    username=self.admin_name,
                    password_hash=hash_password(ADMIN_PASS),
                    display_name="S6 Admin",
                )
            )
            db.add(Workspace(workspace_id=self.ws, name=f"S6-{self.tag}"))
            db.add(
                WorkspaceMember(workspace_id=self.ws, user_id=self.admin_id, role="WORKSPACE_ADMIN")
            )
            db.add(self._config_row(self.config_a, version=1, dimension=8, status="ACTIVE"))
            db.add(self._config_row(self.config_b, version=2, dimension=12, status="DRAFT"))

    async def cleanup(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            for tbl in (
                "embedding_migrations",
                "generation_migrations",
                "search_entries",
                "index_generations",
                "job_attempts",
                "ingest_jobs",
                "qa_messages",
                "qa_conversations",
                "audit_events",
                "runs",
            ):
                column = "workspace_id"
                await db.execute(text(f"DELETE FROM {tbl} WHERE {column} = :ws"), {"ws": self.ws})
            for tbl in ("source_blobs", "sources", "document_chunks", "document_versions"):
                await db.execute(
                    text(
                        f"DELETE FROM {tbl} WHERE document_id IN "
                        "(SELECT document_id FROM documents WHERE workspace_id = :ws)"
                    ),
                    {"ws": self.ws},
                )
            for tbl in ("documents", "knowledge_bases", "model_configs", "workspace_members"):
                await db.execute(
                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                )
            await db.execute(
                text(
                    "DELETE FROM auth_sessions WHERE user_id IN "
                    "(SELECT user_id FROM users WHERE username LIKE :p)"
                ),
                {"p": f"s6_%{self.tag}%"},
            )
            await db.execute(
                text("DELETE FROM users WHERE username LIKE :p"), {"p": f"s6_%{self.tag}%"}
            )
            await db.execute(
                text("DELETE FROM workspaces WHERE workspace_id = :ws"), {"ws": self.ws}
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


async def _create_kb(client, ws, headers, name: str) -> str:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases",
        json={"name": name, "description": "S6"},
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


async def _start_migration(client, ws, kb, headers, to_config_id) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/retrieval/knowledge-bases/{kb}/embedding-migrations",
        json={"to_config_id": str(to_config_id)},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _plan(client, ws, headers, plan_id: str) -> dict:
    response = await client.get(
        f"/api/v1/workspaces/{ws}/retrieval/embedding-migrations/{plan_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _search_total(client, ws, headers, kb: str, query: str) -> int:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/retrieval/search",
        json={"query": query, "kb_ids": [kb]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["total"]


async def _embedding_status(factory, workspace_id: uuid.UUID, config_id: uuid.UUID) -> str:
    async with factory() as db:
        return (
            await db.execute(
                select(ModelConfig.status).where(
                    ModelConfig.workspace_id == workspace_id,
                    ModelConfig.model_config_id == config_id,
                )
            )
        ).scalar_one()


async def test_embedding_migration_activate_and_rollback_switches_config() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            factory = env.app.state.container.session_factory
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S6库-{env.tag}")
                await _upload(
                    client, env.ws, kb, headers, "alpha.txt", "S6-ALPHA 住宿费上限 600 元。"
                )
                assert await _search_total(client, env.ws, headers, kb, "S6-ALPHA") >= 1

                # 1. 发起迁移：返回规划号与任务号；G1 继续在线服务。
                started = await _start_migration(client, env.ws, kb, headers, env.config_b)
                assert started["status"] == "RUNNING"
                plan = await _plan(client, env.ws, headers, started["plan_id"])
                assert plan["status"] == "READY", plan
                assert (plan["total_documents"], plan["processed_documents"]) == (1, 1)
                assert plan["job_id"] == started["job_id"]
                assert plan["to_generation_id"] == started["to_generation_id"]
                assert await _search_total(client, env.ws, headers, kb, "S6-ALPHA") >= 1

                # 2. 迁移期间新上传：候选代次缺新文档，校验不通过、激活被拒。
                await _upload(client, env.ws, kb, headers, "beta.txt", "S6-BETA 餐补每日 100 元。")
                validate = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/generations/"
                    f"{plan['to_generation_id']}/validate",
                    headers=headers,
                )
                assert validate.status_code == 200, validate.text
                assert validate.json()["passed"] is False, validate.text
                rejected = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/generations/"
                    f"{plan['to_generation_id']}/activate",
                    headers=headers,
                )
                assert rejected.status_code == 409, rejected.text

                # 3. 同一目标配置再次发起 = 补跑；候选代次补齐后可激活。
                rebuilt = await _start_migration(client, env.ws, kb, headers, env.config_b)
                assert rebuilt["plan_id"] == plan["plan_id"]
                rebuilt_plan = await _plan(client, env.ws, headers, plan["plan_id"])
                assert rebuilt_plan["status"] == "READY", rebuilt_plan
                assert (
                    rebuilt_plan["total_documents"],
                    rebuilt_plan["processed_documents"],
                ) == (2, 2)
                validate_again = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/generations/"
                    f"{plan['to_generation_id']}/validate",
                    headers=headers,
                )
                assert validate_again.json()["passed"] is True, validate_again.text
                activated = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/generations/"
                    f"{plan['to_generation_id']}/activate",
                    headers=headers,
                )
                assert activated.status_code == 200, activated.text
                assert activated.json()["status"] == "ACTIVE"

                # 4. 生效配置同事务切换：B ACTIVE、A RETIRED；新配置下检索可用。
                assert await _embedding_status(factory, env.ws, env.config_b) == "ACTIVE"
                assert await _embedding_status(factory, env.ws, env.config_a) == "RETIRED"
                assert await _search_total(client, env.ws, headers, kb, "S6-BETA") >= 1

                # 5. 回滚到 G1：代次与配置一起切回。
                rolled = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/generations/"
                    f"{plan['from_generation_id']}/rollback",
                    json={"reason": "S6 验收回滚"},
                    headers=headers,
                )
                assert rolled.status_code == 200, rolled.text
                assert rolled.json()["status"] == "ACTIVE"
                assert await _embedding_status(factory, env.ws, env.config_a) == "ACTIVE"
                assert await _embedding_status(factory, env.ws, env.config_b) == "RETIRED"
                assert await _search_total(client, env.ws, headers, kb, "S6-ALPHA") >= 1
    finally:
        await env.cleanup()
        env.close()
