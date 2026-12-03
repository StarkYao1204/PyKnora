"""真实 PG + HTTP 端到端测试：登录 → 配模型 → 建库 → 上传 TXT/MD（自动建 G1）→ 重传幂等 → 检索与引用读原文。

运行方式：
    PYKNORA_PG_INTEGRATION=1 uv run --frozen pytest integration-tests/scenarios/s02_ingest_pipeline/test_http_upload_and_search.py -v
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
from sqlalchemy import text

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


async def test_http_e2e_upload_idempotent_search_and_excerpt() -> None:
    port = _free_port()
    server, thread = _start_mock_embedding(port)
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    username = f"e2e_admin_{ws_id.hex[:8]}"
    password = "ChangeMe123!"

    settings = Settings(
        app_env="development",
        database_url=DATABASE_URL,
        session_cookie_name="pyknora_session",
        csrf_cookie_name="pyknora_csrf",
        session_cookie_secure=False,
        master_key="e2e-test-master-key",
        chat_provider="mock",
        chat_model="mock-chat-e2e",
        embedding_provider="mock",
        embedding_model="mock-embedding-e2e",
        embedding_dimension=768,
    )
    app = create_app(settings)

    try:
        async with app.router.lifespan_context(app):
            container = app.state.container
            # 1. 种子化测试用户与工作区
            async with session_scope(container.session_factory) as db:
                db.add(
                    User(
                        user_id=user_id,
                        username=username,
                        password_hash=hash_password(password),
                        display_name="E2E Admin",
                    )
                )
                db.add(Workspace(workspace_id=ws_id, name=f"E2E-{ws_id.hex[:8]}"))
                db.add(
                    WorkspaceMember(
                        workspace_id=ws_id,
                        user_id=user_id,
                        role="WORKSPACE_ADMIN",
                        can_create_kb=True,
                    )
                )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 2. 获取 CSRF + 登录
                r_csrf = await client.get("/api/v1/auth/csrf")
                assert r_csrf.status_code == 200
                csrf_token = r_csrf.json()["data"]["csrf_token"]

                r_login = await client.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": password},
                    headers={"X-CSRF-Token": csrf_token},
                )
                assert r_login.status_code == 200, r_login.text
                csrf_token = r_login.json()["data"]["csrf_token"]
                headers = {"X-CSRF-Token": csrf_token}

                # 3. 通过 HTTP 配置、探活并激活 Embedding 模型
                r_mc = await client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions",
                    json={
                        "provider": "mock",
                        "endpoint": f"http://127.0.0.1:{port}/v1/embeddings",
                        "model_name": "mock-embedding-v1",
                        "api_key": "mock-key",
                        "timeout_ms": 10000,
                    },
                    headers=headers,
                )
                assert r_mc.status_code == 201, r_mc.text
                mc_id = r_mc.json()["data"]["model_config_id"]

                r_probe = await client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions/{mc_id}/probe",
                    headers=headers,
                )
                assert r_probe.status_code == 200, r_probe.text

                r_act = await client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions/{mc_id}/activation",
                    headers=headers,
                )
                assert r_act.status_code == 200, r_act.text

                # 4. 建知识库（不手动建 G1，验证首次上传自动初始化 G1）
                r_kb = await client.post(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases",
                    json={"name": "E2E报销库", "description": "端到端测试"},
                    headers=headers,
                )
                assert r_kb.status_code == 201, r_kb.text
                kb_id = r_kb.json()["kb_id"]

                # 5. 首次上传 Markdown 文件
                content = "# 报销制度\n差旅住宿费上限 600 元，编号 GH-27-W。\n".encode()
                r_up1 = await client.post(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
                    files={"file": ("policy.md", content, "text/markdown")},
                    headers=headers,
                )
                assert r_up1.status_code == 201, r_up1.text
                up1 = r_up1.json()
                assert up1["verdict"] == "NEW"
                assert up1["job_status"] == "SUCCEEDED", up1.get("reason")
                assert up1["indexed_chunks"] > 0

                # 验证版本列表状态已更新为 READY
                r_vers = await client.get(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{up1['document_id']}/versions"
                )
                assert r_vers.status_code == 200
                assert r_vers.json()[0]["status"] == "READY"

                # 6. 同内容重传 → 幂等 SKIPPED
                r_up2 = await client.post(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
                    files={"file": ("policy.md", content, "text/markdown")},
                    headers=headers,
                )
                assert r_up2.status_code == 201, r_up2.text
                up2 = r_up2.json()
                assert up2["verdict"] == "UNCHANGED"
                assert up2["job_status"] == "SKIPPED"
                assert up2["version_id"] == up1["version_id"]

                # 7. 授权检索 → 返回非空结果且带真实正文
                r_search = await client.post(
                    f"/api/v1/workspaces/{ws_id}/retrieval/search",
                    json={"query": "GH-27-W", "kb_ids": [kb_id], "top_k": 5},
                    headers=headers,
                )
                assert r_search.status_code == 200, r_search.text
                search_data = r_search.json()
                assert search_data["total"] >= 1, search_data
                first_hit = search_data["items"][0]
                assert "GH-27-W" in first_hit["text"]

                # 8. 引用二次鉴权读取原文
                r_ex = await client.post(
                    f"/api/v1/workspaces/{ws_id}/retrieval/excerpts",
                    json=first_hit["ref"],
                    headers=headers,
                )
                assert r_ex.status_code == 200, r_ex.text
                assert "GH-27-W" in r_ex.json()["text"]

                # 9. 启动就绪检测 + 管理员配置检索参数 + QA 问答（返回 Chat 答复与引用来源）
                r_ready = await client.get(f"/api/v1/workspaces/{ws_id}/model-configs/readiness")
                assert r_ready.status_code == 200, r_ready.text
                assert r_ready.json()["data"]["ready"] is True

                r_set = await client.put(
                    f"/api/v1/workspaces/{ws_id}/retrieval/settings",
                    json={"top_k": 5, "min_score": 0.0},
                    headers=headers,
                )
                assert r_set.status_code == 200, r_set.text

                r_qa = await client.post(
                    f"/api/v1/workspaces/{ws_id}/qa/ask",
                    json={"query": "GH-27-W", "kb_ids": [kb_id]},
                    headers=headers,
                )
                assert r_qa.status_code == 200, r_qa.text
                qa_data = r_qa.json()
                assert qa_data["grounded"] is True
                assert "GH-27-W" in qa_data["answer"]
                assert len(qa_data["citations"]) >= 1

            # 清理本次 E2E 测试数据
            async with session_scope(container.session_factory) as db:
                for tbl in (
                    "search_entries",
                    "generation_migrations",
                    "index_generations",
                    "job_attempts",
                    "ingest_jobs",
                    "source_blobs",
                    "sources",
                    "document_versions",
                    "documents",
                    "kb_access",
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
                            {"ws": ws_id},
                        )
                    else:
                        await db.execute(
                            text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": ws_id}
                        )
                await db.execute(
                    text("DELETE FROM auth_sessions WHERE user_id = :u"), {"u": user_id}
                )
                await db.execute(text("DELETE FROM users WHERE user_id = :u"), {"u": user_id})
    finally:
        server.should_exit = True
        thread.join(timeout=3)
