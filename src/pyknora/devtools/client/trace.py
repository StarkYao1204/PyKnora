"""Allowlist-based sanitized HTTP trace recorder for api_trace.jsonl."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

ALLOWED_TRACE_HEADERS = frozenset(
    {
        "x-request-id",
        "content-type",
        "x-mock-scenario",
        "x-pyknora-target-mode",
    }
)

SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "password",
        "api_key",
        "secret",
        "csrf",
        "session",
        "confirmation_token",
        "overwrite_token",
    }
)


class ApiTraceRecord(BaseModel):
    """Single sanitized API trace event for evidence export."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ts: str
    step: str
    method: str
    path: str
    status_code: int
    latency_ms: int
    request_id: str | None = None
    error_code: str | None = None
    redacted_headers: dict[str, str]


def sanitize_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Keep only explicitly allowlisted non-sensitive HTTP headers."""
    out: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in ALLOWED_TRACE_HEADERS:
            out[k.lower()] = v
    return out


def sanitize_path(raw_path: str) -> str:
    """Mask any potentially sensitive query parameters while preserving route structure."""
    parts = urlsplit(raw_path)
    if not parts.query:
        return parts.path
    cleaned = [
        (k, "***" if k.lower() in SENSITIVE_QUERY_KEYS else v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit(("", "", parts.path, urlencode(cleaned), ""))


class TraceRecorder:
    """Collects sanitized ApiTraceRecord entries and writes JSONL evidence files."""

    def __init__(self) -> None:
        self._records: list[ApiTraceRecord] = []

    @property
    def records(self) -> list[ApiTraceRecord]:
        return list(self._records)

    def clear(self) -> None:
        self._records.clear()

    def record(
        self,
        *,
        step: str,
        method: str,
        path: str,
        status_code: int,
        latency_ms: int,
        request_id: str | None,
        error_code: str | None,
        response_headers: Mapping[str, str],
        ts: datetime | None = None,
    ) -> ApiTraceRecord:
        stamp = (
            (ts or datetime.now(UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")
        )
        entry = ApiTraceRecord(
            ts=stamp,
            step=step,
            method=method.upper(),
            path=sanitize_path(path),
            status_code=status_code,
            latency_ms=max(0, latency_ms),
            request_id=request_id,
            error_code=error_code,
            redacted_headers=sanitize_headers(response_headers),
        )
        self._records.append(entry)
        return entry

    def export_jsonl(self, path: Path) -> int:
        """Write all recorded trace entries as UTF-8 LF JSONL."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [item.model_dump_json() for item in self._records]
        content = ("\n".join(lines) + "\n") if lines else ""
        path.write_text(content, encoding="utf-8", newline="\n")
        return len(lines)
