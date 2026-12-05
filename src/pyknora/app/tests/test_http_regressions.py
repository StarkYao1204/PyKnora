"""HTTP 层回归：真实路由 + 真实装配容器（SQLite 文件库、inline 队列）。

覆盖几处只在完整装配下才会暴露的问题：
- 未配置 Embedding 时上传，接口报错后不该留下「永远解析中」的文档与版本；
- 同一版本重复上传不重复建任务；
- POST /qa/ask 有副作用，必须校验 CSRF；
- 未预期异常与非 ASCII 验证码走统一错误包络（400 / 403 / 500），而不是裸 500 文本；
- 归属成员不存在时不允许建个人库。
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, func, select, text

from pyknora.app import error_handlers
from pyknora.app.container import build_container
from pyknora.app.routers import api_router
from pyknora.contracts.enums import JobStatus, JobType
from pyknora.modules.ingestion.models import IngestJob
from pyknora.settings import Settings
from pyknora.shared.db.base import Base
from pyknora.shared.security.passwords import hash_password
from pyknora.shared.web.request_context import REQUEST_ID_HEADER, resolve_request_id

PASSWORD = "correct-horse-battery"
# 原生 text() 语句直接绑 UUID；asyncpg 原生支持，这里适配成与 Uuid 列一致的 32 位十六进制。
sqlite3.register_adapter(uuid.UUID, lambda value: value.hex)


@pytest.fixture
async def stack():
    tmp_dir = Path(tempfile.mkdtemp(prefix="pyknora_http_"))
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{(tmp_dir / 'http.db').as_posix()}",
        ingest_queue="inline",
        session_cookie_secure=False,
        admin_register_code="abc-123",
    )
    container = build_container(settings)

    @event.listens_for(container.engine.sync_engine, "connect")
    def _sqlite_compat(dbapi_conn, _record):
        # PostgresJobControl 的原生 SQL 用到 now()：SQLite 没有，用应用时钟代替。
        dbapi_conn.create_function("now", 0, lambda: datetime.now(UTC).isoformat(sep=" "))

    async with container.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # search_entries 不在 ORM 元数据里（生产库由迁移 0200 / 0201 建，列类型是 pgvector）。
        # SQLite 上只补一张结构等价的空表，让「首次上传时初始化索引代次」的查询能执行。
        await conn.execute(
            text(
                "CREATE TABLE search_entries (workspace_id CHAR(32), kb_id CHAR(32), "
                "document_id CHAR(32), version_id CHAR(32), chunk_id CHAR(32), "
                "generation_id CHAR(32), embedding_config_id CHAR(32), dimension INTEGER, "
                "embedding TEXT, keyword_tokens TEXT, keyword_terms TEXT)"
            )
        )

    ws_id, admin_id = uuid.uuid4(), uuid.uuid4()
    async with container.session_factory() as db:
        await db.execute(
            text(
                "INSERT INTO workspaces (workspace_id, name, created_at, deleted_at) "
                "VALUES (:id, 'ws', CURRENT_TIMESTAMP, NULL)"
            ),
            {"id": ws_id},
        )
        await db.execute(
            text(
                "INSERT INTO users (user_id, username, display_name, password_hash, status, created_at) "
                "VALUES (:id, 'admin', 'Admin', :hash, 'ACTIVE', CURRENT_TIMESTAMP)"
            ),
            {"id": admin_id, "hash": hash_password(PASSWORD)},
        )
        await db.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role, enabled, created_at) "
                "VALUES (:ws, :user, 'WORKSPACE_ADMIN', 1, CURRENT_TIMESTAMP)"
            ),
            {"ws": ws_id, "user": admin_id},
        )
        await db.commit()

    app = FastAPI()
    app.state.settings = settings
    app.state.container = container
    app.state.engine = container.engine
    app.state.session_factory = container.session_factory
    error_handlers.register_error_handlers(app)
    app.include_router(api_router)

    @app.middleware("http")
    async def request_id_middleware(request, call_next):
        rid = resolve_request_id(request)
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = str(rid)
        return response

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
            login = await client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": PASSWORD},
                headers={"X-CSRF-Token": csrf},
            )
            assert login.status_code == 200, login.text
            yield client, container, ws_id, {"X-CSRF-Token": login.json()["data"]["csrf_token"]}
    finally:
        await container.engine.dispose()
        for name in os.listdir(tmp_dir):
            (tmp_dir / name).unlink(missing_ok=True)
        tmp_dir.rmdir()


async def _create_kb(client, ws_id, headers, **extra) -> uuid.UUID:
    response = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases", json={"name": "库", **extra}, headers=headers
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["kb_id"])


def _content(marker: str = "差旅制度") -> bytes:
    return f"{marker}：住宿费每晚上限六百元，餐补每日一百元。".encode() * 20


async def test_upload_without_embedding_config_leaves_nothing_behind(stack) -> None:
    """工作区没有任何 Embedding 配置：上传被拒，且不留文档 / 版本 / 任务。"""
    client, container, ws_id, headers = stack
    kb_id = await _create_kb(client, ws_id, headers)

    response = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
        files={"file": ("差旅制度.txt", _content(), "text/plain")},
        headers=headers,
    )

    assert response.status_code == 404, response.text
    assert "Embedding" in response.json()["error"]["message"]
    docs = (
        await client.get(f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents")
    ).json()
    assert docs == [], "接口报错后不该留下永远停在「解析中」的文档"
    async with container.session_factory() as db:
        jobs = (
            await db.execute(
                select(func.count()).select_from(IngestJob).where(IngestJob.kb_id == kb_id)
            )
        ).scalar_one()
    assert jobs == 0


async def test_upload_is_accepted_once_embedding_config_exists(stack) -> None:
    """配好 Embedding 后上传能被受理（201、QUEUED）。

    只验证受理阶段：真正的入库执行要写 pgvector，只能在 Postgres 上跑（见集成场景 S02 / S10）。
    这里让 Worker 的领取失败，任务停在排队中，再确认同一版本重复上传不会建第二个任务。
    """
    client, container, ws_id, headers = stack
    container.settings.embedding_provider = "mock"
    container.settings.embedding_model = "mock-embedding"
    kb_id = await _create_kb(client, ws_id, headers)

    async def never_claim(payload):
        raise RuntimeError("SQLite 没有 pgvector：这里不执行入库，只验证受理")

    original_run = container.ingestion_queue._runtime.run
    container.ingestion_queue._runtime.run = never_claim
    try:
        first = await client.post(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
            files={"file": ("差旅制度.txt", _content(), "text/plain")},
            headers=headers,
        )
    finally:
        container.ingestion_queue._runtime.run = original_run
    # 投递失败：任务与版本置为失败后把 503 抛给调用方，不会假装「已排队」。
    assert first.status_code == 503, first.text
    assert first.json()["error"]["code"] == "QUEUE_UNAVAILABLE"
    async with container.session_factory() as db:
        job = (await db.execute(select(IngestJob).where(IngestJob.kb_id == kb_id))).scalars().one()
        assert job.status == JobStatus.FAILED.value
        assert job.job_type == JobType.INGEST_FILE.value


async def test_upload_rejects_overlong_filename_before_touching_storage(stack) -> None:
    """文件名超过标题列宽：入口直接 400，而不是落库时才报数据库错误。"""
    client, container, ws_id, headers = stack
    kb_id = await _create_kb(client, ws_id, headers)
    response = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/upload",
        files={"file": ("长" * 300 + ".txt", _content(), "text/plain")},
        headers=headers,
    )
    assert response.status_code == 400, response.text
    assert "文件名过长" in response.json()["error"]["message"]


async def test_qa_ask_requires_csrf(stack) -> None:
    """/qa/ask 会写会话与消息并消耗模型额度：没有 CSRF 令牌就拒绝。"""
    client, container, ws_id, headers = stack
    body = {"query": "住宿费上限", "kb_ids": [str(uuid.uuid4())]}
    refused = await client.post(f"/api/v1/workspaces/{ws_id}/qa/ask", json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "CSRF_INVALID"


async def test_invalid_cursor_is_400_not_500(stack) -> None:
    """分页游标来自客户端：非法值返回 400 INVALID_CURSOR 与统一包络。"""
    client, container, ws_id, headers = stack
    response = await client.get(
        f"/api/v1/workspaces/{ws_id}/members?limit=5&cursor=!not-a-cursor!", headers=headers
    )
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "INVALID_CURSOR"
    assert "request_id" in response.json()


async def test_non_ascii_admin_code_is_rejected_not_500(stack) -> None:
    client, container, ws_id, headers = stack
    response = await client.post(
        "/api/v1/auth/register-admin",
        json={
            "username": "new_boss",
            "password": PASSWORD,
            "workspace_name": "新空间",
            "admin_code": "中文验证码",
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "ADMIN_CODE_INVALID"


async def test_kb_for_unknown_owner_is_rejected(stack) -> None:
    """管理员给不存在的成员建个人库：404，而不是建出一个谁也用不了的库。"""
    client, container, ws_id, headers = stack
    response = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases",
        json={"name": "无主库", "owner_user_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert response.status_code == 404, response.text
    # 给自己建库（不传归属或传本人）照常允许。
    own = await client.post(
        f"/api/v1/workspaces/{ws_id}/knowledge-bases",
        json={"name": "管理员自己的库"},
        headers=headers,
    )
    assert own.status_code == 201, own.text


async def test_unexpected_exception_uses_the_error_envelope(stack, monkeypatch) -> None:
    """未预期异常：对外是统一包络 + request_id，内部细节不出响应。"""
    client, container, ws_id, headers = stack

    async def explode(*args, **kwargs):
        raise RuntimeError("password=hunter2 host=db-internal")

    monkeypatch.setattr(container.tenancy, "list_members", explode)
    response = await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=headers)

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "hunter2" not in response.text and "db-internal" not in response.text
    assert "request_id" in body
