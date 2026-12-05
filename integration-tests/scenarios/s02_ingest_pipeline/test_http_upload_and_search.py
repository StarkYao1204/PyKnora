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
        ingest_queue="inline",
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
                db.add(WorkspaceMember(workspace_id=ws_id, user_id=user_id, role="WORKSPACE_ADMIN"))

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
                # 201 = 任务已受理并进入队列；是否处理完以轮询任务详情为准。
                assert up1["job_status"] == "QUEUED", up1.get("reason")

                # 验证版本列表状态已更新为 READY
                r_vers = await client.get(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{up1['document_id']}/versions"
                )
                assert r_vers.status_code == 200
                assert r_vers.json()[0]["status"] == "READY"

                # 6. 同内容重传 → 幂等命中：200 + SKIPPED，不建任务
                r_up2 = await client.post(
                    f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
                    files={"file": ("policy.md", content, "text/markdown")},
                    headers=headers,
                )
                assert r_up2.status_code == 200, r_up2.text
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
                    json={"query": {"top_k": 5, "min_score": 0.0}},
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
                    "knowledge_bases",
                    "model_configs",
                    "qa_messages",
                    "qa_conversations",
                    "audit_events",
                    "runs",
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


async def test_http_member_document_ownership_isolation() -> None:
    """S3 归属隔离（真实 PG）：管理员建号 A / 注册 + 审核出 B → 各传各的文档 →

    - A、B 检索都只命中自己上传的内容（生效版本集合按归属过滤）；
    - B 打不开 A 的文档（404）、A 看不到 B 的任务（404，任务按发起人可见）；
    - B 的文档列表只有自己那份；管理员检索与列表看到全部；
    - 审核前的 B 登录被拒（403 ACCOUNT_PENDING），通过后可登录。
    """
    port = _free_port()
    server, thread = _start_mock_embedding(port)
    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    tag = ws_id.hex[:8]
    admin_name = f"own_admin_{tag}"
    user_a_name = f"own_user_a_{tag}"
    user_b_name = f"own_user_b_{tag}"
    admin_pass = "ChangeMe123!"
    member_pass = "MemberPass-12345"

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
        ingest_queue="inline",
    )
    app = create_app(settings)

    # 注册 / 登录限流桶按来源地址持久化在共享测试库里；用独立来源 IP，
    # 既不因其他场景累计而被锁，也不污染它们的桶。
    hex_tag = uuid.uuid4().hex
    test_client = (
        f"10.{int(hex_tag[0:2], 16)}.{int(hex_tag[2:4], 16)}.{int(hex_tag[4:6], 16)}",
        54321,
    )

    try:
        async with app.router.lifespan_context(app):
            container = app.state.container
            # 1. 种子化管理员与工作区
            async with session_scope(container.session_factory) as db:
                db.add(
                    User(
                        user_id=admin_id,
                        username=admin_name,
                        password_hash=hash_password(admin_pass),
                        display_name="Own Admin",
                    )
                )
                db.add(Workspace(workspace_id=ws_id, name=f"OWN-{tag}"))
                db.add(
                    WorkspaceMember(workspace_id=ws_id, user_id=admin_id, role="WORKSPACE_ADMIN")
                )

            transport = httpx.ASGITransport(app=app, client=test_client)

            async def _login(
                client: httpx.AsyncClient, username: str, password: str, expected: int = 200
            ) -> dict[str, str]:
                r_csrf = await client.get("/api/v1/auth/csrf")
                assert r_csrf.status_code == 200
                r = await client.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": password},
                    headers={"X-CSRF-Token": r_csrf.json()["data"]["csrf_token"]},
                )
                assert r.status_code == expected, r.text
                return {"X-CSRF-Token": r.json()["data"]["csrf_token"]}

            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as admin_client:
                admin_headers = await _login(admin_client, admin_name, admin_pass)

                # 2. 配置并激活 Embedding 模型（mock 服务）
                r_mc = await admin_client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions",
                    json={
                        "provider": "mock",
                        "endpoint": f"http://127.0.0.1:{port}/v1/embeddings",
                        "model_name": "mock-embedding-v1",
                        "api_key": "mock-key",
                        "timeout_ms": 10000,
                    },
                    headers=admin_headers,
                )
                assert r_mc.status_code == 201, r_mc.text
                mc_id = r_mc.json()["data"]["model_config_id"]
                r_probe = await admin_client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions/{mc_id}/probe",
                    headers=admin_headers,
                )
                assert r_probe.status_code == 200, r_probe.text
                r_act = await admin_client.post(
                    f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions/{mc_id}/activation",
                    headers=admin_headers,
                )
                assert r_act.status_code == 200, r_act.text

                # 4. 管理员直接建普通用户 A（无需审核，建好即 ACTIVE）
                r_a = await admin_client.post(
                    f"/api/v1/workspaces/{ws_id}/members/create-user",
                    json={
                        "username": user_a_name,
                        "display_name": "User A",
                        "password": member_pass,
                        "role": "USER",
                    },
                    headers=admin_headers,
                )
                assert r_a.status_code == 201, r_a.text
                user_a_id = r_a.json()["data"]["user"]["user_id"]

                # 5. 访客 B 自助注册 → 待审 → 登录被拒（403 ACCOUNT_PENDING）→ 管理员审核通过
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as reg_client:
                    r_csrf = await reg_client.get("/api/v1/auth/csrf")
                    r_reg = await reg_client.post(
                        "/api/v1/auth/register",
                        json={"username": user_b_name, "password": member_pass},
                        headers={"X-CSRF-Token": r_csrf.json()["data"]["csrf_token"]},
                    )
                    assert r_reg.status_code == 201, r_reg.text
                    assert r_reg.json()["data"]["status"] == "PENDING"
                    r_pending_login = await reg_client.post(
                        "/api/v1/auth/login",
                        json={"username": user_b_name, "password": member_pass},
                        headers={"X-CSRF-Token": r_csrf.json()["data"]["csrf_token"]},
                    )
                    assert r_pending_login.status_code == 403, r_pending_login.text
                    assert "ACCOUNT_PENDING" in r_pending_login.text

                r_pending = await admin_client.get(
                    f"/api/v1/workspaces/{ws_id}/registrations", headers=admin_headers
                )
                assert r_pending.status_code == 200, r_pending.text
                pending_rows = [
                    row for row in r_pending.json()["data"] if row["username"] == user_b_name
                ]
                assert pending_rows, r_pending.text
                user_b_id = pending_rows[0]["user_id"]
                r_approve = await admin_client.post(
                    f"/api/v1/workspaces/{ws_id}/registrations/{user_b_id}/approve",
                    headers=admin_headers,
                )
                assert r_approve.status_code == 200, r_approve.text
                assert r_approve.json()["data"]["status"] == "ACTIVE"

                # 3. 管理员替 A、B 各建一个个人知识库（建库仅管理员；一个成员只有一个个人库）
                kb_ids = {}
                for owner_id, suffix in ((user_a_id, "a"), (user_b_id, "b")):
                    r_kb = await admin_client.post(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases",
                        json={
                            "name": f"归属隔离库-{suffix}-{tag}",
                            "description": "S3 真实 PG 用例",
                            "owner_user_id": owner_id,
                        },
                        headers=admin_headers,
                    )
                    assert r_kb.status_code == 201, r_kb.text
                    kb_ids[suffix] = r_kb.json()["kb_id"]
                kb_a, kb_b = kb_ids["a"], kb_ids["b"]

                # 6. A、B 各上传一份内容互不重叠的文档（inline 队列：受理即在进程内完成）
                # marker 取全随机串：两个文档不共享任何词元，避免关键词路顺带命中。
                marker_a = f"owna{uuid.uuid4().hex[:10]}"
                marker_b = f"ownb{uuid.uuid4().hex[:10]}"
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as a_client:
                    a_headers = await _login(a_client, user_a_name, member_pass)
                    r_up_a = await a_client.post(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_a}/documents/upload",
                        files={
                            "file": (
                                "owna.txt",
                                f"甲的样本：编号 {marker_a}，上限 600 元。".encode(),
                                "text/plain",
                            )
                        },
                        headers=a_headers,
                    )
                    assert r_up_a.status_code == 201, r_up_a.text
                    assert r_up_a.json()["verdict"] == "NEW"
                    doc_a_id = r_up_a.json()["document_id"]

                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as b_client:
                    b_headers = await _login(b_client, user_b_name, member_pass)
                    r_up_b = await b_client.post(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_b}/documents/upload",
                        files={
                            "file": (
                                "ownb.txt",
                                f"乙的样本：编号 {marker_b}，上限 700 元。".encode(),
                                "text/plain",
                            )
                        },
                        headers=b_headers,
                    )
                    assert r_up_b.status_code == 201, r_up_b.text
                    assert r_up_b.json()["verdict"] == "NEW"
                    doc_b_id = r_up_b.json()["document_id"]
                    job_b_id = r_up_b.json()["job_id"]

                    # 7. B 只检索得到自己的文档；打不开 A 的文档（他人文档 = 404）
                    # 断言口径：返回项不得引用 A 的 document_id（mock 向量对相近文本有弱相似，
                    # B 自己的文档可能被弱命中，但 A 的文档绝不能出现在 B 的结果里）。
                    r_b_self = await b_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_b, "kb_ids": [kb_b], "top_k": 5},
                        headers=b_headers,
                    )
                    assert r_b_self.status_code == 200, r_b_self.text
                    assert any(
                        item["ref"]["document_id"] == doc_b_id for item in r_b_self.json()["items"]
                    ), r_b_self.text
                    r_b_other = await b_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_a, "kb_ids": [kb_b], "top_k": 5},
                        headers=b_headers,
                    )
                    assert r_b_other.status_code == 200, r_b_other.text
                    assert all(
                        item["ref"]["document_id"] != doc_a_id for item in r_b_other.json()["items"]
                    ), r_b_other.text
                    r_b_doc_a = await b_client.get(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_a}/documents/{doc_a_id}",
                        headers=b_headers,
                    )
                    assert r_b_doc_a.status_code == 404, r_b_doc_a.text
                    r_b_docs = await b_client.get(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_b}/documents",
                        headers=b_headers,
                    )
                    assert r_b_docs.status_code == 200
                    assert [doc["document_id"] for doc in r_b_docs.json()] == [doc_b_id]
                    # B 连 A 的库都打不开（他人的个人库按不存在处理）
                    r_b_kb_a_docs = await b_client.get(
                        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_a}/documents",
                        headers=b_headers,
                    )
                    assert r_b_kb_a_docs.status_code == 404, r_b_kb_a_docs.text

                # 8. A 只检索得到自己的文档；看不到 B 的任务（任务按发起人可见）
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as a_client:
                    a_headers = await _login(a_client, user_a_name, member_pass)
                    r_a_self = await a_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_a, "kb_ids": [kb_a], "top_k": 5},
                        headers=a_headers,
                    )
                    assert r_a_self.status_code == 200, r_a_self.text
                    assert any(
                        item["ref"]["document_id"] == doc_a_id for item in r_a_self.json()["items"]
                    ), r_a_self.text
                    r_a_other = await a_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_b, "kb_ids": [kb_a], "top_k": 5},
                        headers=a_headers,
                    )
                    assert r_a_other.status_code == 200, r_a_other.text
                    assert all(
                        item["ref"]["document_id"] != doc_b_id for item in r_a_other.json()["items"]
                    ), r_a_other.text
                    r_a_job_b = await a_client.get(
                        f"/api/v1/workspaces/{ws_id}/ingestion-jobs/{job_b_id}",
                        headers=a_headers,
                    )
                    assert r_a_job_b.status_code == 404, r_a_job_b.text

                    # 9. 管理员检索与文档列表看到全部
                    r_adm_a = await admin_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_a, "kb_ids": [kb_a], "top_k": 5},
                        headers=admin_headers,
                    )
                    assert r_adm_a.status_code == 200, r_adm_a.text
                    assert any(
                        item["ref"]["document_id"] == doc_a_id for item in r_adm_a.json()["items"]
                    ), r_adm_a.text
                    r_adm_b = await admin_client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": marker_b, "kb_ids": [kb_b], "top_k": 5},
                        headers=admin_headers,
                    )
                    assert r_adm_b.status_code == 200, r_adm_b.text
                    assert any(
                        item["ref"]["document_id"] == doc_b_id for item in r_adm_b.json()["items"]
                    ), r_adm_b.text
                    admin_docs = set()
                    for admin_kb in (kb_a, kb_b):
                        r_adm_docs = await admin_client.get(
                            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{admin_kb}/documents",
                            headers=admin_headers,
                        )
                        assert r_adm_docs.status_code == 200
                        admin_docs |= {doc["document_id"] for doc in r_adm_docs.json()}
                    assert admin_docs == {doc_a_id, doc_b_id}

            # 清理本次测试数据（工作区 + 三个账号）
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
                    "knowledge_bases",
                    "model_configs",
                    "qa_messages",
                    "qa_conversations",
                    "audit_events",
                    "runs",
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
                for uid in (user_a_id, user_b_id, admin_id):
                    await db.execute(
                        text("DELETE FROM auth_sessions WHERE user_id = :u"), {"u": uid}
                    )
                    await db.execute(text("DELETE FROM users WHERE user_id = :u"), {"u": uid})
    finally:
        server.should_exit = True
        thread.join(timeout=3)
