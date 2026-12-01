"""Deterministic Mock Embedding HTTP/ASGI service (contract-aligned, non-production)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from pyknora.devtools.fakes.vectors import deterministic_vector
from pyknora.devtools.guard import assert_devtools_allowed

assert_devtools_allowed()


class MockProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_config_id: UUID
    dimension: int = Field(default=384, ge=1, le=4096)


class MockEmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_config_id: UUID
    dimension: int = Field(default=384, ge=1, le=4096)
    texts: list[str]


@dataclass(slots=True)
class MockEmbeddingsState:
    """In-memory sanitized audit counters (never stores raw input texts or API keys)."""

    default_dim: int = 384
    total_calls: int = 0
    probe_calls: int = 0
    embed_calls: int = 0
    calls_by_config: dict[str, int] = field(default_factory=dict)
    recent_events: list[dict[str, Any]] = field(default_factory=list)

    def reset(self) -> None:
        self.total_calls = 0
        self.probe_calls = 0
        self.embed_calls = 0
        self.calls_by_config.clear()
        self.recent_events.clear()

    def record(
        self,
        *,
        endpoint: str,
        model_config_id: UUID,
        scenario: str,
        text_count: int,
        status_code: int,
    ) -> None:
        self.total_calls += 1
        if endpoint == "probe":
            self.probe_calls += 1
        else:
            self.embed_calls += 1
        cfg_key = str(model_config_id)
        self.calls_by_config[cfg_key] = self.calls_by_config.get(cfg_key, 0) + 1
        self.recent_events.append(
            {
                "call_id": self.total_calls,
                "endpoint": endpoint,
                "model_config_id": cfg_key,
                "scenario": scenario,
                "text_count": text_count,
                "status_code": status_code,
            }
        )


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    retryable: bool,
    request_id: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body = {
        "error": {
            "code": code,
            "message": message,
            "retryable": retryable,
            "details": details,
        },
        "request_id": request_id,
    }
    return JSONResponse(
        status_code=status_code, content=body, headers={"X-Request-ID": request_id}
    )


def create_mock_embeddings_app(default_dim: int = 384) -> FastAPI:
    """Create a deterministic Mock Embedding FastAPI app usable via ASGI or Uvicorn."""
    assert_devtools_allowed()
    state = MockEmbeddingsState(default_dim=default_dim)
    mock_app = FastAPI(title="PyKnora Mock Embeddings", version="0.1.0")
    mock_app.state.mock_state = state

    @mock_app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "OK"}

    @mock_app.post("/v1/probe")
    async def probe(
        payload: MockProbeRequest,
        request: Request,
        x_mock_scenario: str = Header(default="ok"),
    ) -> JSONResponse:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        scenario = x_mock_scenario.strip().lower()
        now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")

        if scenario == "auth_failed":
            state.record(
                endpoint="probe",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=0,
                status_code=401,
            )
            return _error_response(
                status_code=401,
                code="INVALID_CREDENTIALS",
                message="Mock embedding provider rejected credentials.",
                retryable=False,
                request_id=request_id,
            )
        if scenario == "timeout":
            state.record(
                endpoint="probe",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=0,
                status_code=504,
            )
            return _error_response(
                status_code=504,
                code="UPSTREAM_TIMEOUT",
                message="Mock embedding probe timed out.",
                retryable=True,
                request_id=request_id,
            )
        if scenario == "rate_limited":
            state.record(
                endpoint="probe",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=0,
                status_code=429,
            )
            return _error_response(
                status_code=429,
                code="RATE_LIMITED",
                message="Mock embedding provider rate limit exceeded.",
                retryable=True,
                request_id=request_id,
                details={"retry_after_ms": 500},
            )

        state.record(
            endpoint="probe",
            model_config_id=payload.model_config_id,
            scenario=scenario,
            text_count=0,
            status_code=200,
        )
        return JSONResponse(
            status_code=200,
            content={
                "data": {
                    "ok": True,
                    "latency_ms": 8,
                    "checked_at": now_iso,
                    "embedding_dimension": payload.dimension,
                    "failure": None,
                },
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @mock_app.post("/v1/embeddings")
    async def embeddings(
        payload: MockEmbedRequest,
        request: Request,
        x_mock_scenario: str = Header(default="ok"),
        x_mock_target_dim: int | None = Header(default=None),
    ) -> JSONResponse:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        scenario = x_mock_scenario.strip().lower()

        if scenario == "auth_failed":
            state.record(
                endpoint="embeddings",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=len(payload.texts),
                status_code=401,
            )
            return _error_response(
                status_code=401,
                code="INVALID_CREDENTIALS",
                message="Mock embedding provider rejected credentials.",
                retryable=False,
                request_id=request_id,
            )
        if scenario == "rate_limited":
            state.record(
                endpoint="embeddings",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=len(payload.texts),
                status_code=429,
            )
            return _error_response(
                status_code=429,
                code="RATE_LIMITED",
                message="Mock embedding provider rate limit exceeded.",
                retryable=True,
                request_id=request_id,
                details={"retry_after_ms": 500},
            )
        if scenario == "timeout":
            state.record(
                endpoint="embeddings",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=len(payload.texts),
                status_code=504,
            )
            return _error_response(
                status_code=504,
                code="UPSTREAM_TIMEOUT",
                message="Mock embedding request timed out.",
                retryable=True,
                request_id=request_id,
            )
        if scenario == "empty_input" or len(payload.texts) == 0:
            state.record(
                endpoint="embeddings",
                model_config_id=payload.model_config_id,
                scenario=scenario,
                text_count=len(payload.texts),
                status_code=400,
            )
            return _error_response(
                status_code=400,
                code="INVALID_REQUEST",
                message="Embedding input texts must not be empty.",
                retryable=False,
                request_id=request_id,
            )

        out_dim = (
            (x_mock_target_dim or payload.dimension + 1)
            if scenario == "dim_mismatch"
            else payload.dimension
        )
        vectors = [
            deterministic_vector(payload.model_config_id, out_dim, text)
            for text in payload.texts
        ]
        state.record(
            endpoint="embeddings",
            model_config_id=payload.model_config_id,
            scenario=scenario,
            text_count=len(payload.texts),
            status_code=200,
        )
        return JSONResponse(
            status_code=200,
            content={
                "data": {
                    "model_config_id": str(payload.model_config_id),
                    "dimension": out_dim,
                    "vectors": vectors,
                },
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @mock_app.get("/admin/stats")
    async def admin_stats() -> dict[str, Any]:
        return {
            "total_calls": state.total_calls,
            "probe_calls": state.probe_calls,
            "embed_calls": state.embed_calls,
            "calls_by_config": dict(state.calls_by_config),
            "recent_events": list(state.recent_events),
        }

    @mock_app.post("/admin/reset")
    async def admin_reset() -> dict[str, bool]:
        state.reset()
        return {"ok": True}

    return mock_app


app = create_mock_embeddings_app()
