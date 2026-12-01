"""Shared in-memory index and chunk store used by FakeIndexWritePort and FakeRetrievalPort."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from pyknora.devtools.compat.dtos import SearchEntry, SourceLocator, SourceRef

IndexKey = tuple[
    UUID, UUID, UUID, UUID
]  # (workspace_id, version_id, chunk_id, config_id)


@dataclass(frozen=True, slots=True)
class StoredChunk:
    """Stored chunk text and locator metadata for excerpt and retrieval verification."""

    ref: SourceRef
    title: str
    text: str
    locator: SourceLocator


@dataclass(slots=True)
class InMemoryIndexStore:
    """In-memory backing store linking FakeContentReader, FakeIndexWritePort, FakeRetrievalPort."""

    entries: dict[IndexKey, SearchEntry] = field(default_factory=dict)
    chunks: dict[tuple[UUID, UUID, UUID], StoredChunk] = field(default_factory=dict)
    valid_attempts: set[tuple[UUID, UUID, int]] = field(default_factory=set)

    def put_chunk(self, chunk: StoredChunk) -> None:
        key = (chunk.ref.workspace_id, chunk.ref.version_id, chunk.ref.chunk_id)
        self.chunks[key] = chunk

    def get_chunk(
        self, workspace_id: UUID, version_id: UUID, chunk_id: UUID
    ) -> StoredChunk | None:
        return self.chunks.get((workspace_id, version_id, chunk_id))

    def delete_version_chunks(self, workspace_id: UUID, version_id: UUID) -> int:
        keys = [k for k in self.chunks if k[0] == workspace_id and k[1] == version_id]
        for k in keys:
            del self.chunks[k]
        return len(keys)

    def upsert_entry(self, entry: SearchEntry) -> None:
        key: IndexKey = (
            entry.ref.workspace_id,
            entry.ref.version_id,
            entry.ref.chunk_id,
            entry.embedding_config_id,
        )
        self.entries[key] = entry

    def delete_version_entries(
        self,
        workspace_id: UUID,
        version_id: UUID,
        embedding_config_id: UUID | None = None,
    ) -> int:
        keys = [
            k
            for k in self.entries
            if k[0] == workspace_id
            and k[1] == version_id
            and (embedding_config_id is None or k[3] == embedding_config_id)
        ]
        for k in keys:
            del self.entries[k]
        return len(keys)

    def delete_config_entries(
        self, workspace_id: UUID, embedding_config_id: UUID
    ) -> int:
        keys = [
            k
            for k in self.entries
            if k[0] == workspace_id and k[3] == embedding_config_id
        ]
        for k in keys:
            del self.entries[k]
        return len(keys)

    def list_entries(
        self,
        *,
        workspace_id: UUID | None = None,
        version_id: UUID | None = None,
        embedding_config_id: UUID | None = None,
    ) -> list[SearchEntry]:
        result: list[SearchEntry] = []
        for (ws_id, ver_id, _chunk_id, cfg_id), entry in self.entries.items():
            if workspace_id is not None and ws_id != workspace_id:
                continue
            if version_id is not None and ver_id != version_id:
                continue
            if embedding_config_id is not None and cfg_id != embedding_config_id:
                continue
            result.append(entry)
        return result
