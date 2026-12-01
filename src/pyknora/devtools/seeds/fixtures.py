"""Read-only document fixture loader and SHA-256 manifest verifier."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FixtureExpectedOutcome = Literal[
    "READY",
    "REJECT_EMPTY",
    "REJECT_INVALID_ENCODING",
    "REJECT_TOO_LARGE",
]

MAX_UPLOAD_BYTES = 30_000_000


class DocumentFixture(BaseModel):
    """Metadata and integrity expectation for a read-only test document fixture."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fixture_id: str
    relative_path: str
    media_type: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    expected_outcome: FixtureExpectedOutcome
    license_note: str
    source_url: str | None = None

    def resolve_path(self, base_dir: Path | None = None) -> Path:
        root = default_documents_dir() if base_dir is None else base_dir
        return root / self.relative_path

    def read_bytes(self, base_dir: Path | None = None) -> bytes:
        return self.resolve_path(base_dir).read_bytes()


class DocumentManifest(BaseModel):
    """Versioned manifest of read-only document fixtures."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_version: str
    fixtures: tuple[DocumentFixture, ...]


def repo_root() -> Path:
    """Resolve repository root from src/pyknora/devtools/seeds/fixtures.py."""
    return Path(__file__).resolve().parents[4]


def default_documents_dir() -> Path:
    """Return path to test-fixtures/documents/."""
    return repo_root() / "test-fixtures" / "documents"


def compute_sha256(data: bytes) -> str:
    """Return 64-char lowercase hex SHA-256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def load_document_fixtures(
    manifest_path: Path | None = None,
) -> dict[str, DocumentFixture]:
    """Load and validate read-only document fixture definitions from manifest.json."""
    target = (
        default_documents_dir() / "manifest.json"
        if manifest_path is None
        else manifest_path
    )
    raw = json.loads(target.read_text(encoding="utf-8"))
    manifest = DocumentManifest.model_validate(raw)
    result: dict[str, DocumentFixture] = {}
    for item in manifest.fixtures:
        if item.fixture_id in result:
            raise ValueError(f"Duplicate fixture_id in manifest: {item.fixture_id}")
        result[item.fixture_id] = item
    return result


def verify_document_fixture_hashes(
    fixtures: Mapping[str, DocumentFixture],
    *,
    base_dir: Path | None = None,
) -> list[str]:
    """Verify every manifest fixture exists and matches declared sha256 and size_bytes."""
    mismatches: list[str] = []
    root = default_documents_dir() if base_dir is None else base_dir
    for fixture_id, item in fixtures.items():
        path = item.resolve_path(root)
        if not path.is_file():
            mismatches.append(f"{fixture_id}: missing file {path}")
            continue
        raw = path.read_bytes()
        actual_size = len(raw)
        actual_sha = compute_sha256(raw)
        if actual_size != item.size_bytes:
            mismatches.append(
                f"{fixture_id}: size_bytes mismatch (expected {item.size_bytes}, got {actual_size})"
            )
        if actual_sha != item.sha256:
            mismatches.append(
                f"{fixture_id}: sha256 mismatch (expected {item.sha256}, got {actual_sha})"
            )
    return mismatches


def generate_oversized_bytes(size_bytes: int = MAX_UPLOAD_BYTES + 1) -> bytes:
    """Deterministically generate an in-memory payload exceeding the 30MB upload cap."""
    if size_bytes <= MAX_UPLOAD_BYTES:
        raise ValueError(f"size_bytes must exceed {MAX_UPLOAD_BYTES}")
    chunk = b"PyKnora oversized boundary test line 0123456789abcdef.\n"
    repeats = (size_bytes // len(chunk)) + 1
    return (chunk * repeats)[:size_bytes]
