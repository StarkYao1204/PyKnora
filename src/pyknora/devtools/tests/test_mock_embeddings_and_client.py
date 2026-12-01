"""Tests for Mock Embedding HTTP/ASGI service and unified PyKnoraTestClient."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse

from pyknora.devtools.client import PyKnoraTestClient, TraceRecorder
from pyknora.devtools.fakes.vectors import deterministic_vector
from pyknora.devtools.mocks.embeddings import create_mock_embeddings_app


@pytest.mark.asyncio
async def test_mock_embeddings_normal_batch_and_fault_scenarios() -> None:
    app = create_mock_embeddings_app()
    cfg_id = UUID("10000000-0000-4000-8000-000000000501")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://mock-embeddings",
    ) as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "OK"

        probe = await client.post(
            "/v1/probe",
            json={"model_config_id": str(cfg_id), "dimension": 16},
        )
        assert probe.status_code == 200
        assert probe.json()["data"]["embedding_dimension"] == 16

        # Normal batch preserves order & matches FakeModelProviderPort vector formula.
        ok = await client.post(
            "/v1/embeddings",
            json={
                "model_config_id": str(cfg_id),
                "dimension": 16,
                "texts": ["alpha", "beta"],
            },
        )
        assert ok.status_code == 200
        data = ok.json()["data"]
        assert data["dimension"] == 16
        assert data["vectors"][0] == deterministic_vector(cfg_id, 16, "alpha")
        assert data["vectors"][1] == deterministic_vector(cfg_id, 16, "beta")

        # Dimension mismatch injection.
        mismatch = await client.post(
            "/v1/embeddings",
            json={"model_config_id": str(cfg_id), "dimension": 16, "texts": ["alpha"]},
            headers={"X-Mock-Scenario": "dim_mismatch", "X-Mock-Target-Dim": "24"},
        )
        assert mismatch.status_code == 200
        assert mismatch.json()["data"]["dimension"] == 24
        assert len(mismatch.json()["data"]["vectors"][0]) == 24

        # Rate limited (429), timeout (504), auth failed (401), empty input (400).
        rl = await client.post(
            "/v1/embeddings",
            json={"model_config_id": str(cfg_id), "dimension": 16, "texts": ["alpha"]},
            headers={"X-Mock-Scenario": "rate_limited"},
        )
        assert rl.status_code == 429
        assert rl.json()["error"]["code"] == "RATE_LIMITED"
        assert rl.json()["error"]["retryable"] is True

        timeout = await client.post(
            "/v1/embeddings",
            json={"model_config_id": str(cfg_id), "dimension": 16, "texts": ["alpha"]},
            headers={"X-Mock-Scenario": "timeout"},
        )
        assert timeout.status_code == 504
        assert timeout.json()["error"]["code"] == "UPSTREAM_TIMEOUT"

        empty = await client.post(
            "/v1/embeddings",
            json={"model_config_id": str(cfg_id), "dimension": 16, "texts": []},
        )
        assert empty.status_code == 400
        assert empty.json()["error"]["code"] == "INVALID_REQUEST"

        stats = await client.get("/admin/stats")
        assert stats.status_code == 200
        stats_json = stats.json()
        assert stats_json["total_calls"] == 6
        assert "alpha" not in json.dumps(stats_json)

        await client.post("/admin/reset")
        assert (await client.get("/admin/stats")).json()["total_calls"] == 0


@pytest.mark.asyncio
async def test_rest_client_csrf_rotation_and_sanitized_trace_export(
    tmp_path: Path,
) -> None:
    mini_app = FastAPI()

    @mini_app.get("/api/v1/auth/csrf")
    async def csrf(response: Response) -> dict[str, object]:
        response.set_cookie("__Host-pyknora_session", "pre-login-secret-cookie")
        response.headers["X-Request-ID"] = "req-csrf-1"
        return {"data": {"csrf_token": "csrf-pre-login"}, "request_id": "req-csrf-1"}

    @mini_app.post("/api/v1/auth/login")
    async def login(x_csrf_token: str = Header(...)) -> JSONResponse:
        assert x_csrf_token == "csrf-pre-login"
        resp = JSONResponse(
            content={
                "data": {
                    "csrf_token": "csrf-post-login",
                    "user": {"username": "alice"},
                },
                "request_id": "req-login-2",
            },
            headers={"X-Request-ID": "req-login-2"},
        )
        resp.set_cookie("__Host-pyknora_session", "post-login-secret-cookie")
        return resp

    @mini_app.post("/api/v1/workspaces/{workspace_id}/knowledge-bases")
    async def create_kb(
        workspace_id: str, x_csrf_token: str = Header(...)
    ) -> JSONResponse:
        assert x_csrf_token == "csrf-post-login"
        return JSONResponse(
            status_code=201,
            content={"data": {"workspace_id": workspace_id}, "request_id": "req-kb-3"},
            headers={"X-Request-ID": "req-kb-3"},
        )

    recorder = TraceRecorder()
    async with PyKnoraTestClient.from_asgi_app(
        mini_app, trace_recorder=recorder
    ) as client:
        login_res = await client.login("alice", "SuperSecretPassword!")
        login_res.assert_status(200)
        assert client.csrf_token == "csrf-post-login"

        kb_res = await client.create_kb(
            UUID("10000000-0000-4000-8000-000000000001"), "PolicyKB"
        )
        kb_res.assert_status(201)
        assert kb_res.request_id == "req-kb-3"

    out_file = tmp_path / "api_trace.jsonl"
    written = recorder.export_jsonl(out_file)
    assert written == 3
    text = out_file.read_text(encoding="utf-8")
    assert "req-kb-3" in text
    # Verify sensitive headers, cookies, CSRF tokens, and passwords never leak into trace.
    assert "SuperSecretPassword!" not in text
    assert "post-login-secret-cookie" not in text
    assert "csrf-post-login" not in text
    assert "set-cookie" not in text.lower()
