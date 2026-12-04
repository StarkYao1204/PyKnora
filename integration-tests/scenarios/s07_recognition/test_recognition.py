"""S7 真实 PG 验收：OCR / 多模态 / 图片与 `.doc` 拦截（D9）。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=…/pyknora_test \
      uv run --frozen pytest integration-tests/scenarios/s07_recognition -v
"""

from __future__ import annotations

import io
import os
import socket
import threading
import time
import uuid

import httpx
import pytest
import uvicorn
from PIL import Image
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


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (24, 16), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _scanned_pdf() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, format="PDF")
    return buffer.getvalue()


class Env:
    def __init__(self, *, min_valid_chars: int = 20, with_recognition: bool = True) -> None:
        self.port = _free_port()
        self.server, self.thread = _start_mock_embedding(self.port)
        self.ws = uuid.uuid4()
        self.admin_id = uuid.uuid4()
        self.tag = self.ws.hex[:8]
        self.admin_name = f"s7_admin_{self.tag}"
        recognition = (
            {
                "ocr_backend": "mock",
                "vision_provider": "mock",
                "vision_model": "mock-vision",
            }
            if with_recognition
            else {"ocr_backend": "disabled"}
        )
        self.settings = Settings(
            app_env="development",
            database_url=DATABASE_URL,
            session_cookie_name="pyknora_session",
            csrf_cookie_name="pyknora_csrf",
            session_cookie_secure=False,
            master_key="s7-test-master-key",
            chat_provider="mock",
            chat_model="mock-chat-s7",
            embedding_provider="mock",
            embedding_model="mock-embedding-s7",
            embedding_dimension=768,
            ingest_queue="inline",
            ocr_min_valid_chars=min_valid_chars,
            **recognition,
        )
        self.app = create_app(self.settings)

    async def seed(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            db.add(
                User(
                    user_id=self.admin_id,
                    username=self.admin_name,
                    password_hash=hash_password(ADMIN_PASS),
                    display_name="S7 Admin",
                )
            )
            db.add(Workspace(workspace_id=self.ws, name=f"S7-{self.tag}"))
            db.add(
                WorkspaceMember(workspace_id=self.ws, user_id=self.admin_id, role="WORKSPACE_ADMIN")
            )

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
                await db.execute(
                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                )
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
                {"p": f"s7_%{self.tag}%"},
            )
            await db.execute(
                text("DELETE FROM users WHERE username LIKE :p"), {"p": f"s7_%{self.tag}%"}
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
        json={"name": name, "description": "S7"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["kb_id"]


async def _upload(client, ws, kb, headers, filename: str, content: bytes, mime: str) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
        files={"file": (filename, content, mime)},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _job(client, ws, headers, job_id: str) -> dict:
    response = await client.get(f"/api/v1/workspaces/{ws}/ingestion-jobs/{job_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _chunk_text(factory, ws: uuid.UUID, document_id: str) -> str:
    async with factory() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT text FROM document_chunks WHERE workspace_id = :ws "
                    "AND document_id = :doc ORDER BY chunk_no"
                ),
                {"ws": ws, "doc": uuid.UUID(document_id)},
            )
        ).all()
    return "\n".join(row[0] for row in rows)


async def _search_total(client, ws, headers, kb: str, query: str) -> int:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/retrieval/search",
        json={"query": query, "kb_ids": [kb]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["total"]


async def test_scanned_pdf_and_image_are_recognized_and_searchable() -> None:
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
                kb = await _create_kb(client, env.ws, headers, f"S7库-{env.tag}")

                pdf = await _upload(
                    client, env.ws, kb, headers, "scan.pdf", _scanned_pdf(), "application/pdf"
                )
                assert (await _job(client, env.ws, headers, pdf["job_id"]))["status"] == "SUCCEEDED"
                pdf_text = await _chunk_text(factory, env.ws, pdf["document_id"])
                assert "OCR识别正文" in pdf_text
                assert await _search_total(client, env.ws, headers, kb, "扫描件") >= 1

                image = await _upload(client, env.ws, kb, headers, "scan.png", _png(), "image/png")
                assert (await _job(client, env.ws, headers, image["job_id"]))[
                    "status"
                ] == "SUCCEEDED"
                assert "OCR识别正文" in await _chunk_text(factory, env.ws, image["document_id"])
    finally:
        await env.cleanup()
        env.close()


async def test_short_ocr_falls_back_to_vision() -> None:
    env = Env(min_valid_chars=1000)
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            factory = env.app.state.container.session_factory
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S7降级-{env.tag}")
                image = await _upload(client, env.ws, kb, headers, "scan.png", _png(), "image/png")
                assert (await _job(client, env.ws, headers, image["job_id"]))[
                    "status"
                ] == "SUCCEEDED"
                chunk_text = await _chunk_text(factory, env.ws, image["document_id"])
                assert "多模态解析正文" in chunk_text
                assert "OCR识别正文" not in chunk_text
    finally:
        await env.cleanup()
        env.close()


async def test_missing_recognition_config_fails_with_hint() -> None:
    env = Env(with_recognition=False)
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S7未配置-{env.tag}")
                image = await _upload(client, env.ws, kb, headers, "scan.png", _png(), "image/png")
                job = await _job(client, env.ws, headers, image["job_id"])
                assert job["status"] == "FAILED"
                assert "需要 OCR 或多模态模型" in (job["failure_reason"] or "")
    finally:
        await env.cleanup()
        env.close()


async def test_legacy_doc_is_rejected_with_415() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers, f"S7拦截-{env.tag}")

                by_suffix = await client.post(
                    f"/api/v1/workspaces/{env.ws}/knowledge-bases/{kb}/documents/upload",
                    files={"file": ("legacy.doc", b"binary-word", "application/msword")},
                    headers=headers,
                )
                assert by_suffix.status_code == 415, by_suffix.text
                assert "另存为 .docx" in by_suffix.text

                ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"renamed"
                by_magic = await client.post(
                    f"/api/v1/workspaces/{env.ws}/knowledge-bases/{kb}/documents/upload",
                    files={"file": ("renamed.txt", ole, "text/plain")},
                    headers=headers,
                )
                assert by_magic.status_code == 415, by_magic.text
                assert "另存为 .docx" in by_magic.text
    finally:
        await env.cleanup()
        env.close()
