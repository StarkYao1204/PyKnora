"""真实 PG + Redis + Celery Worker 端到端测试：上传 201 → 后台 Worker 处理 → 轮询到成功 → 检索命中。

验证的是「API 只投递、Worker 在另一个进程里执行」这条真实链路：
- 上传接口立刻返回 201，不等待解析与嵌入；
- 任务由独立 Worker 进程领取并跑完；
- broker 不可用时上传返回 503，任务被置为失败而不是永远排队。

运行方式（先启动依赖：docker compose -f docker/docker-compose.test.yml up -d）：

    $env:PYKNORA_PG_INTEGRATION="1"
    $env:PYKNORA_CELERY_INTEGRATION="1"
    $env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
    $env:PYKNORA_TEST_REDIS_URL="redis://localhost:6379/1"
    uv run --frozen pytest integration-tests/scenarios/s03_queue_chain -v
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from sqlalchemy import select

from pyknora.app.celery_app import create_celery_app
from pyknora.app.main import create_app
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.ingestion.models import IngestJob
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.shared.security.passwords import hash_password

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
MASTER_KEY = "celery-chain-test-master-key"
CONTENT = "# 报销制度\n差旅住宿费上限 600 元，编号 GH-27-W。\n".encode()


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "app_env": "test",
        "database_url": DATABASE_URL,
        "redis_url": REDIS_URL,
        "ingest_queue": "celery",
        "session_cookie_name": "pyknora_session",
        "csrf_cookie_name": "pyknora_csrf",
        "session_cookie_secure": False,
        "master_key": MASTER_KEY,
        "embedding_provider": "mock",
        "embedding_model": "mock-embedding-e2e",
        "embedding_dimension": 768,
    }
    return Settings(**{**base, **overrides})


def _free_port() -> int:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return reserved.getsockname()[1]


def _worker_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Worker 子进程的环境：与 API 侧同一套数据库、broker、主密钥与离线替身。"""
    return {
        **os.environ,
        "APP_ENV": "test",
        "DATABASE_URL": DATABASE_URL,
        "REDIS_URL": REDIS_URL,
        "MASTER_KEY": MASTER_KEY,
        "EMBEDDING_PROVIDER": "mock",
        "EMBEDDING_MODEL": "mock-embedding-e2e",
        "EMBEDDING_DIMENSION": "768",
        # 测试里巡检没有意义，关掉 beat 让子进程只做消费。
        "WORKER_BEAT": "false",
        **(extra_env or {}),
    }


@contextmanager
def _background_worker(
    settings: Settings, *, extra_env: dict[str, str] | None = None
) -> Iterator[subprocess.Popen]:
    """起一个独立的 Worker 进程，等它向 broker 注册完毕后再放行。"""
    process = subprocess.Popen(  # noqa: S603 - 固定参数启动本项目的 Worker
        [sys.executable, "-m", "pyknora.worker", "--pool=solo"],
        cwd=REPO_ROOT,
        env=_worker_env(extra_env),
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


async def _seed_and_login(app) -> tuple[httpx.AsyncClient, dict[str, str], uuid.UUID]:
    container = app.state.container
    ws_id, user_id = uuid.uuid4(), uuid.uuid4()
    username = f"queue_admin_{ws_id.hex[:8]}"
    password = "ChangeMe123!"
    async with session_scope(container.session_factory) as db:
        db.add(
            User(
                user_id=user_id,
                username=username,
                password_hash=hash_password(password),
                display_name="Queue Admin",
            )
        )
        db.add(Workspace(workspace_id=ws_id, name=f"Queue-{ws_id.hex[:8]}"))
        db.add(WorkspaceMember(workspace_id=ws_id, user_id=user_id, role="WORKSPACE_ADMIN"))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    await client.__aenter__()
    r_csrf = await client.get("/api/v1/auth/csrf")
    r_login = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={"X-CSRF-Token": r_csrf.json()["data"]["csrf_token"]},
    )
    assert r_login.status_code == 200, r_login.text
    headers = {"X-CSRF-Token": r_login.json()["data"]["csrf_token"]}
    return client, headers, ws_id


async def _create_kb(
    client: httpx.AsyncClient, headers: dict[str, str], ws_id: uuid.UUID
) -> uuid.UUID:
    response = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases",
        json={"name": f"队列库-{ws_id.hex[:6]}", "description": "真实队列链路"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["kb_id"])


async def _upload(client, headers, ws_id, kb_id):
    return await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
        files={"file": ("policy.md", CONTENT, "text/markdown")},
        headers=headers,
    )


async def test_upload_is_handled_by_background_worker() -> None:
    settings = _settings()
    with _background_worker(settings):
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            client, headers, ws_id = await _seed_and_login(app)
            try:
                kb_id = await _create_kb(client, headers, ws_id)

                # 1. 上传立即返回 201：接口不等解析与嵌入
                started = time.perf_counter()
                first = await _upload(client, headers, ws_id, kb_id)
                elapsed = time.perf_counter() - started
                assert first.status_code == 201, first.text
                body = first.json()
                assert body["verdict"] == "NEW"
                assert body["job_status"] == "QUEUED"
                assert elapsed < 5.0, f"上传接口耗时 {elapsed:.1f}s，疑似在请求内同步执行"

                # 2. 轮询任务详情，直到 Worker 把任务跑完
                job_id = body["job_id"]
                final = None
                for _ in range(240):
                    status = await client.get(f"/api/v1/workspaces/{ws_id}/ingestion-jobs/{job_id}")
                    assert status.status_code == 200, status.text
                    final = status.json()
                    if final["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                        break
                    await asyncio.sleep(0.5)
                assert final is not None and final["status"] == "SUCCEEDED", final

                # 3. 内容已可检索
                search = await client.post(
                    f"/api/v1/workspaces/{ws_id}/retrieval/search",
                    json={"query": "GH-27-W", "kb_ids": [str(kb_id)], "top_k": 5},
                    headers=headers,
                )
                assert search.status_code == 200, search.text
                assert search.json()["total"] >= 1, search.json()

                # 4. 同内容重传：幂等命中 200 + SKIPPED，不再进队列
                again = await _upload(client, headers, ws_id, kb_id)
                assert again.status_code == 200, again.text
                assert again.json()["job_status"] == "SKIPPED"
                assert again.json()["job_id"] is None
            finally:
                await client.__aexit__(None, None, None)


async def test_concurrent_uploads_are_all_accepted_immediately() -> None:
    """多设备同时上传：每个请求都立即拿到 201、互不阻塞，最终都由 Worker 处理成功。"""
    settings = _settings()
    with _background_worker(settings):
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            client, headers, ws_id = await _seed_and_login(app)
            try:
                kb_id = await _create_kb(client, headers, ws_id)
                docs = [
                    (f"doc_{index}.md", f"# 制度 {index}\n条款编号 KB-{index:02d}-Z。\n".encode())
                    for index in range(3)
                ]
                url = f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload"
                started = time.perf_counter()
                responses = await asyncio.gather(
                    *(
                        client.post(
                            url,
                            files={"file": (name, content, "text/markdown")},
                            headers=headers,
                        )
                        for name, content in docs
                    )
                )
                elapsed = time.perf_counter() - started
                assert [response.status_code for response in responses] == [201, 201, 201], [
                    response.text for response in responses
                ]
                assert elapsed < 5.0, f"三个并发上传耗时 {elapsed:.1f}s"

                job_ids = [response.json()["job_id"] for response in responses]
                finals: dict[str, str] = {}
                for _ in range(240):
                    for job_id in job_ids:
                        if job_id in finals:
                            continue
                        status = await client.get(
                            f"/api/v1/workspaces/{ws_id}/ingestion-jobs/{job_id}"
                        )
                        state = status.json()["status"]
                        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                            finals[job_id] = state
                    if len(finals) == len(job_ids):
                        break
                    await asyncio.sleep(0.5)
                assert set(finals.values()) == {"SUCCEEDED"}, finals

                for index in range(3):
                    search = await client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": f"KB-0{index}-Z", "kb_ids": [str(kb_id)], "top_k": 5},
                        headers=headers,
                    )
                    assert search.json()["total"] >= 1, f"doc_{index} 没有被检索到"
            finally:
                await client.__aexit__(None, None, None)


async def test_upload_returns_503_when_broker_is_down() -> None:
    # 端口 1 上没有服务：连接被拒，等价于 broker 宕机。
    settings = _settings(redis_url="redis://127.0.0.1:1/0")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        client, headers, ws_id = await _seed_and_login(app)
        try:
            kb_id = await _create_kb(client, headers, ws_id)
            started = time.perf_counter()
            response = await _upload(client, headers, ws_id, kb_id)
            elapsed = time.perf_counter() - started
            assert response.status_code == 503, response.text
            error = response.json()["error"]
            assert error["code"] == "QUEUE_UNAVAILABLE"
            assert error["retryable"] is True
            # 客户端连接 2 秒连不上就放弃、不重试：broker 不可用不能长时间拖住请求。
            assert elapsed < 5.0, f"broker 不可用时耗时 {elapsed:.1f}s"

            # 任务已登记但没进队列：必须置为 FAILED，不能停在 QUEUED
            async with app.state.session_factory() as db:
                jobs = (
                    (
                        await db.execute(
                            select(IngestJob).where(
                                IngestJob.workspace_id == ws_id,
                                IngestJob.job_type == "INGEST_FILE",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            assert [job.status for job in jobs] == ["FAILED"]
        finally:
            await client.__aexit__(None, None, None)


# ── 自动重试经过真实的 Celery 重投 ───────────────────────────────────────


class _FlakyEmbeddings:
    """OpenAI 兼容的模型网关替身：第一笔真实嵌入请求返回 503，之后正常返回。

    探测请求（``input == ["probe"]``）始终放行，这样模型配置能先通过探测并启用。
    ``real_calls`` 记录收到的真实嵌入请求数。向量取固定的非零常量：本测试只验证
    队列与重试链路，命中与否靠关键词一路。
    """

    def __init__(self, *, dimension: int = 384, fails_left: int = 1) -> None:
        self.vector = [round((index % 17 + 1) / 18.0, 4) for index in range(dimension)]
        self.fails_left = fails_left
        self.real_calls = 0

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not scope["path"].endswith("/embeddings"):
            await self._reply(send, 404, {"error": {"message": "not found"}})
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        inputs = json.loads(body or b"{}").get("input")
        if not isinstance(inputs, list) or not inputs:
            await self._reply(send, 400, {"error": {"message": "input must be a non-empty list"}})
            return
        if inputs != ["probe"]:
            self.real_calls += 1
            if self.fails_left > 0:
                self.fails_left -= 1
                await self._reply(
                    send, 503, {"error": {"message": "upstream temporarily unavailable"}}
                )
                return
        await self._reply(
            send,
            200,
            {
                "data": [
                    {"index": index, "embedding": self.vector} for index in range(len(inputs))
                ],
                "model": "flaky-embedding",
            },
        )

    @staticmethod
    async def _reply(send, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def _start_flaky_embedding(port: int) -> tuple[uvicorn.Server, threading.Thread, _FlakyEmbeddings]:
    gateway = _FlakyEmbeddings()
    server = uvicorn.Server(uvicorn.Config(gateway, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, gateway


async def _activate_http_embedding(
    client: httpx.AsyncClient, headers: dict[str, str], ws_id: uuid.UUID, port: int
) -> None:
    """通过接口配置一个走真实 HTTP 的 Embedding 模型（指向本测试的网关替身）。"""
    created = await client.post(
        f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions",
        json={
            "provider": "openai_compatible",
            "endpoint": f"http://127.0.0.1:{port}/v1/embeddings",
            "model_name": "mock-embedding-v1",
            "api_key": "mock-key",
            "timeout_ms": 10000,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    model_config_id = created.json()["data"]["model_config_id"]
    base = f"/api/v1/workspaces/{ws_id}/model-configs/EMBEDDING/versions/{model_config_id}"
    probed = await client.post(f"{base}/probe", headers=headers)
    assert probed.status_code == 200, probed.text
    activated = await client.post(f"{base}/activation", headers=headers)
    assert activated.status_code == 200, activated.text


async def test_transient_failure_is_retried_by_worker_and_succeeds() -> None:
    """模型网关第一次 503：Worker 判为瞬时错误 → 任务带着新尝试号回到队列 →
    Celery 退避后重投 → 第二次成功。中途轮询能看到「排队中、将重试」。"""
    port = _free_port()
    server, thread, gateway = _start_flaky_embedding(port)
    settings = _settings(job_retry_base_delay_seconds=3)
    try:
        with _background_worker(settings, extra_env={"JOB_RETRY_BASE_DELAY_SECONDS": "3"}):
            app = create_app(settings)
            async with app.router.lifespan_context(app):
                client, headers, ws_id = await _seed_and_login(app)
                try:
                    await _activate_http_embedding(client, headers, ws_id, port)
                    kb_id = await _create_kb(client, headers, ws_id)
                    accepted = await _upload(client, headers, ws_id, kb_id)
                    assert accepted.status_code == 201, accepted.text
                    job_id = accepted.json()["job_id"]

                    observed: list[tuple[str, int, bool]] = []
                    final = None
                    for _ in range(400):
                        status = await client.get(
                            f"/api/v1/workspaces/{ws_id}/ingestion-jobs/{job_id}"
                        )
                        final = status.json()
                        observed.append((final["status"], final["attempt_no"], final["will_retry"]))
                        if final["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                            break
                        await asyncio.sleep(0.25)

                    assert final is not None and final["status"] == "SUCCEEDED", final
                    assert final["attempt_no"] == 2
                    # 等待重试的那段时间里：任务是排队中、尝试号已是 2、明确标注将重试。
                    assert ("QUEUED", 2, True) in observed, observed
                    # 网关收到两笔真实嵌入：第一笔 503、第二笔成功。
                    assert gateway.real_calls >= 2
                    assert gateway.fails_left == 0
                    search = await client.post(
                        f"/api/v1/workspaces/{ws_id}/retrieval/search",
                        json={"query": "GH-27-W", "kb_ids": [str(kb_id)], "top_k": 5},
                        headers=headers,
                    )
                    assert search.json()["total"] >= 1, search.json()
                finally:
                    await client.__aexit__(None, None, None)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
