"""S4 真实 PG 验收：运行记录、审计、引用脱敏与撤权、RRF 门控、vector 模式。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=…/pyknora_test \
      uv run --frozen pytest integration-tests/scenarios/s04_qa_trust -v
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

from pyknora.app.main import create_app
from pyknora.devtools.mocks.embeddings import create_mock_embeddings_app
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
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
PASSWORD = "ChangeMe-1234567"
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
        self.admin_name = f"s4_admin_{self.tag}"
        self.settings = Settings(
            app_env="development",
            database_url=DATABASE_URL,
            session_cookie_name="pyknora_session",
            csrf_cookie_name="pyknora_csrf",
            session_cookie_secure=False,
            master_key="s4-test-master-key",
            chat_provider="mock",
            chat_model="mock-chat-s4",
            embedding_provider="mock",
            embedding_model="mock-embedding-s4",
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
                    display_name="S4 Admin",
                )
            )
            db.add(Workspace(workspace_id=self.ws, name=f"S4-{self.tag}"))
            db.add(
                WorkspaceMember(workspace_id=self.ws, user_id=self.admin_id, role="WORKSPACE_ADMIN")
            )

    async def cleanup(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            from sqlalchemy import text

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
                if tbl == "document_versions":
                    await db.execute(
                        text(
                            "DELETE FROM document_versions WHERE document_id IN "
                            "(SELECT document_id FROM documents WHERE workspace_id = :ws)"
                        ),
                        {"ws": self.ws},
                    )
                elif tbl == "document_chunks":
                    await db.execute(
                        text("DELETE FROM document_chunks WHERE workspace_id = :ws"),
                        {"ws": self.ws},
                    )
                else:
                    await db.execute(
                        text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                    )
            await db.execute(
                text(
                    "DELETE FROM auth_sessions WHERE user_id IN "
                    "(SELECT user_id FROM users WHERE username LIKE :p)"
                ),
                {"p": f"s4_%{self.tag}%"},
            )
            await db.execute(
                text("DELETE FROM users WHERE username LIKE :p"), {"p": f"s4_%{self.tag}%"}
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
        json={"name": name, "description": "S4"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["kb_id"]


async def _upload(client, ws, kb, headers, filename: str, text: str) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
        files={"file": (filename, text.encode(), "text/plain")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _audit_actions(client, ws, headers, action: str) -> list[dict]:
    response = await client.get(
        f"/api/v1/workspaces/{ws}/audit-events",
        params={"limit": 50},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    items = response.json()["data"]["items"]
    matched = [item for item in items if item["action"] == action]
    assert matched, f"未找到审计动作 {action}；现有：{[item['action'] for item in items]}"
    return matched


async def test_qa_trust_pipeline_audit_and_revocation() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S4库-{env.tag}")
                await _upload(
                    client,
                    env.ws,
                    kb,
                    headers,
                    "policy.txt",
                    "差旅住宿费上限 600 元，编号 S4-TRUST-01。",
                )

                # 1. 同步问答：回答类型 ANSWER，引用不含正文，只存定位与哈希。
                response = await client.post(
                    f"/api/v1/workspaces/{env.ws}/qa/ask",
                    json={"query": "S4-TRUST-01", "kb_ids": [kb]},
                    headers=headers,
                )
                assert response.status_code == 200, response.text
                data = response.json()
                assert data["answer_kind"] == "ANSWER", data
                assert data["grounded"] is True
                assert data["citations"], data
                citation = data["citations"][0]
                assert "text" not in citation and len(citation["quote_hash"]) == 64

                # 2. 运行记录有数据且终态 COMPLETED。
                run = await client.get(
                    f"/api/v1/workspaces/{env.ws}/runs/{data['run_id']}", headers=headers
                )
                assert run.status_code == 200, run.text
                assert run.json()["data"]["status"] == "COMPLETED"

                # 3. 历史引用读取：quote_hash 一致 → 200；篡改 → 410。
                excerpt_body = citation["ref"]
                ok = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/excerpts",
                    params={"quote_hash": citation["quote_hash"]},
                    json=excerpt_body,
                    headers=headers,
                )
                assert ok.status_code == 200, ok.text
                assert ok.json()["quote_hash"] == citation["quote_hash"]
                bad = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/excerpts",
                    params={"quote_hash": "0" * 64},
                    json=excerpt_body,
                    headers=headers,
                )
                assert bad.status_code == 410, bad.text

                # 4. 审计：登录成功、建库可查。
                assert await _audit_actions(client, env.ws, headers, "LOGIN_SUCCEEDED")
                assert await _audit_actions(client, env.ws, headers, "KB_CREATED")

                # 5. 删除知识库 → 审计可查；历史引用立即读不到。
                deleted = await client.delete(
                    f"/api/v1/workspaces/{env.ws}/knowledge-bases/{kb}",
                    params={"confirm": True},
                    headers=headers,
                )
                assert deleted.status_code == 200, deleted.text
                assert await _audit_actions(client, env.ws, headers, "KB_DELETED")
                gone = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/excerpts",
                    json=excerpt_body,
                    headers=headers,
                )
                assert gone.status_code in (404, 410), gone.text
    finally:
        await env.cleanup()
        env.close()


async def test_rrf_gate_refuses_and_vector_mode_trace() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S4门控-{env.tag}")
                await _upload(
                    client, env.ws, kb, headers, "gate.txt", "发薪日为每月 15 日，编号 S4-GATE-02。"
                )

                # vector 模式：只走向量一路（响应里能看出实际召回模式）。
                search = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/search",
                    json={"query": "S4-GATE-02", "kb_ids": [kb], "mode": "vector"},
                    headers=headers,
                )
                assert search.status_code == 200, search.text
                assert search.json()["retrieval"]["recall"] == "vector"
                hybrid = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/search",
                    json={"query": "S4-GATE-02", "kb_ids": [kb]},
                    headers=headers,
                )
                assert hybrid.json()["retrieval"]["recall"] == "hybrid"

                # 关掉精排并把 RRF 阈值调到 1.0：RRF 分数量纲是 1/(k+rank)，任何候选都过不了，
                # 检索为空并触发拒答。（精排开启时生效的是 min_score，不是 RRF 阈值。）
                settings = await client.put(
                    f"/api/v1/workspaces/{env.ws}/retrieval/settings",
                    json={
                        "query": {
                            "top_k": 5,
                            "min_score": 0.0,
                            "rrf_min_score": 1.0,
                            "rerank_enabled": False,
                        }
                    },
                    headers=headers,
                )
                assert settings.status_code == 200, settings.text
                empty = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/search",
                    json={"query": "S4-GATE-02", "kb_ids": [kb]},
                    headers=headers,
                )
                assert empty.json()["total"] == 0, empty.text

                refused = await client.post(
                    f"/api/v1/workspaces/{env.ws}/qa/ask",
                    json={"query": "S4-GATE-02", "kb_ids": [kb]},
                    headers=headers,
                )
                assert refused.status_code == 200, refused.text
                body = refused.json()
                assert body["answer_kind"] == "NONE"
                assert body["citations"] == []
                assert "未找到" in body["answer"]

                # 普通用户建库 403，并留下越权审计。
                created = await client.post(
                    f"/api/v1/workspaces/{env.ws}/members/create-user",
                    json={
                        "username": f"s4_user_{env.tag}",
                        "display_name": "S4 User",
                        "password": PASSWORD,
                        "role": "USER",
                    },
                    headers=headers,
                )
                assert created.status_code == 201, created.text
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as user_client:
                    user_headers = await _login(user_client, f"s4_user_{env.tag}", PASSWORD)
                    denied = await user_client.post(
                        f"/api/v1/workspaces/{env.ws}/knowledge-bases",
                        json={"name": f"越权-{env.tag}", "description": ""},
                        headers=user_headers,
                    )
                    assert denied.status_code == 403, denied.text
                assert await _audit_actions(client, env.ws, headers, "ACCESS_DENIED")
    finally:
        await env.cleanup()
        env.close()
