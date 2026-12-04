"""S8 端到端九步：真实 PG + 真实 Celery Worker。

九步：验证码注册管理员 → 配模型（Embedding / Chat）→ 建库 → 上传 → Worker 入库 →
轮询成功 → 重复上传 200 → 检索 → 流式问答 + 同步问答。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_CELERY_INTEGRATION=1 \
      PYKNORA_TEST_DATABASE_URL=…/pyknora_test PYKNORA_TEST_REDIS_URL=redis://localhost:6379/1 \
      uv run --frozen pytest integration-tests/scenarios/s08_e2e -v
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from pyknora.app.celery_app import create_celery_app
from pyknora.app.main import create_app
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope

pytestmark = pytest.mark.skipif(
    os.environ.get("PYKNORA_PG_INTEGRATION") != "1"
    or os.environ.get("PYKNORA_CELERY_INTEGRATION") != "1",
    reason="需要真实 PG（已迁移）与 Redis，并由 PYKNORA_CELERY_INTEGRATION=1 显式开启",
)

DATABASE_URL = os.environ.get(
    "PYKNORA_TEST_DATABASE_URL",
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test",
)
REDIS_URL = os.environ.get("PYKNORA_TEST_REDIS_URL", "redis://localhost:6379/1")
REPO_ROOT = Path(__file__).resolve().parents[3]
MASTER_KEY = "s8-e2e-master-key"
ADMIN_CODE = "S8-E2E-CODE"
ADMIN_PASS = "AdminPass-2026!"


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=DATABASE_URL,
        redis_url=REDIS_URL,
        ingest_queue="celery",
        session_cookie_name="pyknora_session",
        csrf_cookie_name="pyknora_csrf",
        session_cookie_secure=False,
        master_key=MASTER_KEY,
        admin_register_code=ADMIN_CODE,
    )


def _worker_env() -> dict[str, str]:
    return {
        **os.environ,
        "APP_ENV": "test",
        "DATABASE_URL": DATABASE_URL,
        "REDIS_URL": REDIS_URL,
        "MASTER_KEY": MASTER_KEY,
        "OCR_BACKEND": "mock",
        "WORKER_BEAT": "false",
    }


@contextmanager
def _background_worker(settings: Settings) -> Iterator[subprocess.Popen]:
    process = subprocess.Popen(  # noqa: S603 - 固定参数启动本项目 Worker
        [sys.executable, "-m", "pyknora.worker", "--pool=solo"],
        cwd=REPO_ROOT,
        env=_worker_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        inspector = create_celery_app(settings).control.inspect(timeout=1)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Worker 进程提前退出，退出码 {process.returncode}")
            if inspector.ping():
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Worker 在 90 秒内没有向 broker 注册")
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def _csrf(response: httpx.Response) -> str:
    return response.json()["data"]["csrf_token"]


async def _poll_job(client: httpx.AsyncClient, ws: uuid.UUID, job_id: str) -> dict:
    final: dict = {}
    for _ in range(240):
        response = await client.get(f"/api/v1/workspaces/{ws}/ingestion-jobs/{job_id}")
        assert response.status_code == 200, response.text
        final = response.json()
        if final["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return final
        await asyncio.sleep(0.5)
    return final


async def _activate_model(client, ws, headers, model_type: str, model_name: str) -> str:
    created = await client.post(
        f"/api/v1/workspaces/{ws}/model-configs/{model_type}/versions",
        json={
            "provider": "mock",
            "endpoint": f"mock://{model_type.lower()}",
            "model_name": model_name,
            "api_key": "sk-s8-test",
            "timeout_ms": 1000,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    config_id = created.json()["data"]["model_config_id"]
    probed = await client.post(
        f"/api/v1/workspaces/{ws}/model-configs/{model_type}/versions/{config_id}/probe",
        headers=headers,
    )
    assert probed.status_code == 200, probed.text
    assert probed.json()["data"]["ok"] is True, probed.text
    activated = await client.post(
        f"/api/v1/workspaces/{ws}/model-configs/{model_type}/versions/{config_id}/activation",
        headers=headers,
    )
    assert activated.status_code == 200, activated.text
    return config_id


async def test_nine_step_flow_on_real_pg_and_worker() -> None:
    settings = _settings()
    tag = uuid.uuid4().hex[:8]
    username = f"s8_admin_{tag}"
    with _background_worker(settings):
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            ws: uuid.UUID | None = None
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                try:
                    # 1. 验证码注册管理员（自动登录）
                    csrf = _csrf(await client.get("/api/v1/auth/csrf"))
                    registered = await client.post(
                        "/api/v1/auth/register-admin",
                        json={
                            "username": username,
                            "password": ADMIN_PASS,
                            "display_name": "S8 Admin",
                            "workspace_name": f"S8-{tag}",
                            "admin_code": ADMIN_CODE,
                        },
                        headers={"X-CSRF-Token": csrf},
                    )
                    assert registered.status_code == 201, registered.text
                    headers = {"X-CSRF-Token": _csrf(registered)}
                    workspaces = await client.get("/api/v1/workspaces", headers=headers)
                    assert workspaces.status_code == 200, workspaces.text
                    ws = uuid.UUID(workspaces.json()["data"]["items"][0]["workspace_id"])

                    # 2. 配模型：Embedding + Chat（mock 探测成功）
                    await _activate_model(client, ws, headers, "EMBEDDING", "mock-embedding-s8")
                    await _activate_model(client, ws, headers, "CHAT", "mock-chat-s8")

                    # 3. 建库
                    kb_response = await client.post(
                        f"/api/v1/workspaces/{ws}/knowledge-bases",
                        json={"name": f"S8库-{tag}", "description": "端到端九步"},
                        headers=headers,
                    )
                    assert kb_response.status_code == 201, kb_response.text
                    kb = kb_response.json()["kb_id"]

                    # 4. 上传（201）
                    upload = await client.post(
                        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
                        files={
                            "file": (
                                "policy.md",
                                "# 报销制度\n差旅住宿费上限 600 元，编号 S8-E2E-01。\n".encode(),
                                "text/markdown",
                            )
                        },
                        headers=headers,
                    )
                    assert upload.status_code == 201, upload.text
                    body = upload.json()
                    assert body["job_status"] == "QUEUED"

                    # 5+6. 真实 Worker 入库 → 轮询到 SUCCEEDED
                    final = await _poll_job(client, ws, body["job_id"])
                    assert final["status"] == "SUCCEEDED", final

                    # 7. 同内容重传 → 200 SKIPPED
                    again = await client.post(
                        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
                        files={
                            "file": (
                                "policy.md",
                                "# 报销制度\n差旅住宿费上限 600 元，编号 S8-E2E-01。\n".encode(),
                                "text/markdown",
                            )
                        },
                        headers=headers,
                    )
                    assert again.status_code == 200, again.text
                    assert again.json()["job_status"] == "SKIPPED"

                    # 8. 检索命中
                    search = await client.post(
                        f"/api/v1/workspaces/{ws}/retrieval/search",
                        json={"query": "S8-E2E-01", "kb_ids": [kb], "top_k": 5},
                        headers=headers,
                    )
                    assert search.status_code == 200, search.text
                    assert search.json()["total"] >= 1, search.json()

                    # 9a. 流式问答：事件顺序与引用脱敏
                    streamed = await client.post(
                        f"/api/v1/workspaces/{ws}/qa/ask",
                        json={
                            "query": "S8-E2E-01 的住宿上限是多少？",
                            "kb_ids": [kb],
                            "stream": True,
                        },
                        headers=headers,
                    )
                    assert streamed.status_code == 200, streamed.text
                    text_body = streamed.text
                    positions = [
                        text_body.find("event: meta"),
                        text_body.find("event: delta"),
                        text_body.find("event: citations"),
                        text_body.find("event: done"),
                    ]
                    assert all(position >= 0 for position in positions), text_body
                    assert positions == sorted(positions), positions
                    assert '"quote_hash"' in text_body

                    # 9b. 同步问答：同答案同引用，且落库
                    sync = await client.post(
                        f"/api/v1/workspaces/{ws}/qa/ask",
                        json={"query": "S8-E2E-01 的住宿上限是多少？", "kb_ids": [kb]},
                        headers=headers,
                    )
                    assert sync.status_code == 200, sync.text
                    answer = sync.json()
                    assert answer["answer_kind"] == "ANSWER", answer
                    assert answer["citations"], answer
                    assert "text" not in answer["citations"][0]
                    run = await client.get(
                        f"/api/v1/workspaces/{ws}/runs/{answer['run_id']}", headers=headers
                    )
                    assert run.status_code == 200, run.text
                    assert run.json()["data"]["status"] == "COMPLETED"
                finally:
                    if ws is not None:
                        async with session_scope(app.state.container.session_factory) as db:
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
                                await db.execute(
                                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"),
                                    {"ws": ws},
                                )
                            for tbl in (
                                "source_blobs",
                                "sources",
                                "document_chunks",
                                "document_versions",
                            ):
                                await db.execute(
                                    text(
                                        f"DELETE FROM {tbl} WHERE document_id IN "
                                        "(SELECT document_id FROM documents "
                                        " WHERE workspace_id = :ws)"
                                    ),
                                    {"ws": ws},
                                )
                            for tbl in (
                                "documents",
                                "knowledge_bases",
                                "model_configs",
                                "workspace_members",
                            ):
                                await db.execute(
                                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"),
                                    {"ws": ws},
                                )
                            await db.execute(
                                text(
                                    "DELETE FROM auth_sessions WHERE user_id IN "
                                    "(SELECT user_id FROM users WHERE username = :name)"
                                ),
                                {"name": username},
                            )
                            await db.execute(
                                text("DELETE FROM workspaces WHERE workspace_id = :ws"),
                                {"ws": ws},
                            )
                            await db.execute(
                                text("DELETE FROM users WHERE username = :name"),
                                {"name": username},
                            )
