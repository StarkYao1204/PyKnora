"""Unified async REST test client supporting ASGI harness and real HTTP targets."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Self
from uuid import UUID, uuid4

import httpx

from pyknora.devtools.client.trace import TraceRecorder
from pyknora.devtools.compat.enums import GrantLevel

API_PREFIX = "/api/v1"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True, slots=True)
class ApiCallResult:
    """Normalized HTTP response wrapper with extracted data/error and request_id."""

    status_code: int
    request_id: str | None
    latency_ms: int
    data: Any
    error: dict[str, Any] | None
    raw_bytes: bytes
    headers: dict[str, str]

    @property
    def error_code(self) -> str | None:
        if isinstance(self.error, dict):
            code = self.error.get("code")
            return str(code) if code is not None else None
        return None

    def assert_status(self, expected: int, *, context: str = "") -> ApiCallResult:
        """Assert exact HTTP status code with request_id and error context on failure."""
        if self.status_code != expected:
            prefix = f"{context}: " if context else ""
            raise AssertionError(
                f"{prefix}expected HTTP {expected}, got {self.status_code} "
                f"(error_code={self.error_code}, request_id={self.request_id})"
            )
        return self


class PyKnoraTestClient:
    """Async REST client managing CSRF rotation, session cookies, idempotency, and tracing."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        target_mode: str,
        trace_recorder: TraceRecorder | None = None,
    ) -> None:
        self._client = client
        self._target_mode = target_mode
        self._trace = trace_recorder if trace_recorder is not None else TraceRecorder()
        self._csrf_token: str | None = None

    @classmethod
    def from_base_url(
        cls,
        base_url: str,
        *,
        trace_recorder: TraceRecorder | None = None,
        timeout: float = 30.0,
    ) -> PyKnoraTestClient:
        http_client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout)
        return cls(http_client, target_mode="real", trace_recorder=trace_recorder)

    @classmethod
    def from_asgi_app(
        cls,
        app: Any,
        *,
        base_url: str = "https://testserver",
        trace_recorder: TraceRecorder | None = None,
    ) -> PyKnoraTestClient:
        transport = httpx.ASGITransport(app=app)
        http_client = httpx.AsyncClient(transport=transport, base_url=base_url)
        return cls(http_client, target_mode="harness", trace_recorder=trace_recorder)

    @property
    def target_mode(self) -> str:
        return self._target_mode

    @property
    def trace_recorder(self) -> TraceRecorder:
        return self._trace

    @property
    def csrf_token(self) -> str | None:
        return self._csrf_token

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def clear_session(self) -> None:
        """Reset cookies and cached CSRF token (e.g., before switching user)."""
        self._client.cookies.clear()
        self._csrf_token = None

    async def fetch_csrf(self, *, step: str = "auth.csrf") -> str:
        res = await self.request(
            "GET", f"{API_PREFIX}/auth/csrf", step=step, auto_csrf=False
        )
        res.assert_status(200, context="GET /auth/csrf")
        token = str(res.data["csrf_token"])
        self._csrf_token = token
        return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        step: str = "api.call",
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        data: Mapping[str, Any] | None = None,
        files: Any = None,
        headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        auto_csrf: bool = True,
        mock_scenario: str | None = None,
    ) -> ApiCallResult:
        upper_method = method.upper()
        req_headers: dict[str, str] = dict(headers) if headers else {}
        if auto_csrf and upper_method in MUTATING_METHODS:
            if not self._csrf_token:
                await self.fetch_csrf(step=f"{step}.auto_csrf")
            if self._csrf_token and "X-CSRF-Token" not in req_headers:
                req_headers["X-CSRF-Token"] = self._csrf_token
        if idempotency_key is not None:
            req_headers["Idempotency-Key"] = idempotency_key
        if mock_scenario is not None:
            req_headers["X-Mock-Scenario"] = mock_scenario

        started = time.perf_counter()
        resp = await self._client.request(
            upper_method,
            path,
            params=params,
            json=json,
            data=data,
            files=files,
            headers=req_headers,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        parsed_data: Any = None
        parsed_error: dict[str, Any] | None = None
        request_id = resp.headers.get("X-Request-ID")
        content_type = resp.headers.get("content-type", "")
        if "application/json" in content_type.lower() and resp.content:
            payload = resp.json()
            if isinstance(payload, dict):
                if request_id is None and payload.get("request_id") is not None:
                    request_id = str(payload["request_id"])
                if "data" in payload:
                    parsed_data = payload["data"]
                if "error" in payload and isinstance(payload["error"], dict):
                    parsed_error = payload["error"]
                elif "data" not in payload:
                    parsed_data = payload

        error_code = (
            str(parsed_error["code"])
            if parsed_error and "code" in parsed_error
            else None
        )
        self._trace.record(
            step=step,
            method=upper_method,
            path=str(resp.request.url.raw_path.decode("ascii", errors="replace")),
            status_code=resp.status_code,
            latency_ms=latency_ms,
            request_id=request_id,
            error_code=error_code,
            response_headers=resp.headers,
        )
        return ApiCallResult(
            status_code=resp.status_code,
            request_id=request_id,
            latency_ms=latency_ms,
            data=parsed_data,
            error=parsed_error,
            raw_bytes=resp.content,
            headers=dict(resp.headers),
        )

    # --- Platform (A) endpoints ---

    async def login(
        self,
        username: str,
        password: str,
        *,
        step: str = "auth.login",
    ) -> ApiCallResult:
        await self.fetch_csrf(step=f"{step}.csrf")
        res = await self.request(
            "POST",
            f"{API_PREFIX}/auth/login",
            json={"username": username, "password": password},
            step=step,
        )
        if (
            res.status_code == 200
            and isinstance(res.data, dict)
            and "csrf_token" in res.data
        ):
            self._csrf_token = str(res.data["csrf_token"])
        return res

    async def logout(self, *, step: str = "auth.logout") -> ApiCallResult:
        res = await self.request("POST", f"{API_PREFIX}/auth/logout", step=step)
        self.clear_session()
        return res

    async def me(self, *, step: str = "auth.me") -> ApiCallResult:
        return await self.request("GET", f"{API_PREFIX}/auth/me", step=step)

    async def list_workspaces(self, *, step: str = "workspaces.list") -> ApiCallResult:
        return await self.request("GET", f"{API_PREFIX}/workspaces", step=step)

    async def get_workspace(
        self, workspace_id: UUID, *, step: str = "workspaces.get"
    ) -> ApiCallResult:
        return await self.request(
            "GET", f"{API_PREFIX}/workspaces/{workspace_id}", step=step
        )

    async def grant_kb(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        user_id: UUID,
        level: GrantLevel,
        *,
        step: str = "grants.put",
    ) -> ApiCallResult:
        return await self.request(
            "PUT",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}",
            json={"level": level.value},
            step=step,
        )

    async def revoke_kb(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        user_id: UUID,
        *,
        step: str = "grants.delete",
    ) -> ApiCallResult:
        return await self.request(
            "DELETE",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants/{user_id}",
            step=step,
        )

    # --- Knowledge (B) endpoints ---

    async def create_kb(
        self,
        workspace_id: UUID,
        name: str,
        description: str = "",
        *,
        step: str = "kb.create",
    ) -> ApiCallResult:
        return await self.request(
            "POST",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases",
            json={"name": name, "description": description},
            step=step,
        )

    async def list_kbs(
        self, workspace_id: UUID, *, step: str = "kb.list"
    ) -> ApiCallResult:
        return await self.request(
            "GET",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases",
            step=step,
        )

    async def delete_kb(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        *,
        confirmation_token: str | None = None,
        step: str = "kb.delete",
    ) -> ApiCallResult:
        body: dict[str, Any] = {}
        if confirmation_token is not None:
            body["confirmation_token"] = confirmation_token
        return await self.request(
            "POST",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/deletions",
            json=body,
            step=step,
        )

    async def upload_document(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        *,
        filename: str,
        content: bytes,
        media_type: str = "text/plain; charset=utf-8",
        overwrite_token: str | None = None,
        source_url: str | None = None,
        license_note: str | None = None,
        idempotency_key: str | None = None,
        mock_scenario: str | None = None,
        step: str = "doc.upload",
    ) -> ApiCallResult:
        form_data: dict[str, str] = {}
        if overwrite_token is not None:
            form_data["overwrite_token"] = overwrite_token
        if source_url is not None:
            form_data["source_url"] = source_url
        if license_note is not None:
            form_data["license_note"] = license_note
        return await self.request(
            "POST",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/uploads",
            data=form_data or None,
            files={"file": (filename, content, media_type)},
            idempotency_key=idempotency_key or f"upload-{uuid4()}",
            mock_scenario=mock_scenario,
            step=step,
        )

    async def list_documents(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        *,
        status: str | None = None,
        step: str = "doc.list",
    ) -> ApiCallResult:
        params = {"status": status} if status else None
        return await self.request(
            "GET",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/documents",
            params=params,
            step=step,
        )

    async def get_document(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        document_id: UUID,
        *,
        step: str = "doc.get",
    ) -> ApiCallResult:
        return await self.request(
            "GET",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}",
            step=step,
        )

    async def download_source(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        document_id: UUID,
        version_id: UUID | None = None,
        *,
        step: str = "doc.source",
    ) -> ApiCallResult:
        if version_id is not None:
            path = (
                f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}"
                f"/documents/{document_id}/versions/{version_id}/source"
            )
        else:
            path = (
                f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}"
                f"/documents/{document_id}/source"
            )
        return await self.request("GET", path, step=step)

    async def retry_documents(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        document_ids: Sequence[UUID],
        *,
        idempotency_key: str | None = None,
        step: str = "doc.retry_batch",
    ) -> ApiCallResult:
        return await self.request(
            "POST",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}"
            "/document-retry-batches",
            json={"document_ids": [str(d) for d in document_ids]},
            idempotency_key=idempotency_key or f"retry-{uuid4()}",
            step=step,
        )

    async def delete_documents(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        document_ids: Sequence[UUID],
        *,
        idempotency_key: str | None = None,
        step: str = "doc.delete_batch",
    ) -> ApiCallResult:
        return await self.request(
            "POST",
            f"{API_PREFIX}/workspaces/{workspace_id}/knowledge-bases/{kb_id}"
            "/document-deletion-batches",
            json={"document_ids": [str(d) for d in document_ids]},
            idempotency_key=idempotency_key or f"delete-{uuid4()}",
            step=step,
        )

    async def get_ingestion_job(
        self,
        workspace_id: UUID,
        job_id: UUID,
        *,
        step: str = "job.ingestion.get",
    ) -> ApiCallResult:
        return await self.request(
            "GET",
            f"{API_PREFIX}/workspaces/{workspace_id}/ingestion-jobs/{job_id}",
            step=step,
        )

    async def get_deletion_job(
        self,
        workspace_id: UUID,
        job_id: UUID,
        *,
        step: str = "job.deletion.get",
    ) -> ApiCallResult:
        return await self.request(
            "GET",
            f"{API_PREFIX}/workspaces/{workspace_id}/deletion-jobs/{job_id}",
            step=step,
        )
