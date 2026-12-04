"""应用启动契约测试：空库可启动、OpenAPI 可访问、健康探针与包络形状正确。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from pyknora.app.main import create_app
from pyknora.contracts.identity import LoginInput
from pyknora.settings import Settings


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        database_url="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora",
        ingest_queue="inline",
    )


def test_openapi_accessible(test_settings: Settings) -> None:
    app = create_app(test_settings)
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/live" in response.json()["paths"]


def test_live_returns_ok(test_settings: Settings) -> None:
    app = create_app(test_settings)
    with TestClient(app) as client:
        response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "OK"
    rid = response.headers["X-Request-ID"]
    assert uuid.UUID(rid)
    assert response.json()["request_id"] == rid


def test_live_regenerates_invalid_request_id(test_settings: Settings) -> None:
    app = create_app(test_settings)
    with TestClient(app) as client:
        response = client.get("/api/v1/health/live", headers={"X-Request-ID": "nginx-id"})
    rid = response.headers["X-Request-ID"]
    assert rid != "nginx-id"
    assert uuid.UUID(rid)
    assert response.json()["request_id"] == rid


def test_validation_error_uses_envelope(test_settings: Settings) -> None:
    app = create_app(test_settings)

    @app.post("/api/v1/_test/echo")
    async def echo(payload: LoginInput) -> dict:
        return {"ok": True}

    with TestClient(app) as client:
        response = client.post("/api/v1/_test/echo", json={"username": "alice"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "INVALID_REQUEST"
    assert body["field_errors"][0]["field"] == "password"
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_ready_returns_503_without_migrations(test_settings: Settings) -> None:
    class BrokenConnection:
        async def __aenter__(self) -> None:
            raise RuntimeError("database unavailable")

        async def __aexit__(self, *args: object) -> None:
            return None

    class BrokenEngine:
        def connect(self) -> BrokenConnection:
            return BrokenConnection()

    app = create_app(test_settings)
    with TestClient(app) as client:
        client.app.state.engine = BrokenEngine()
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["data"]["status"] == "NOT_READY"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
