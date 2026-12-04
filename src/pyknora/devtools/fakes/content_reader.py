"""Deterministic in-memory FakeContentReader aligned with ContentReader protocol."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pyknora.devtools.compat.dtos import (
    ActiveScope,
    AuthContext,
    AuthorizedScope,
    SourceExcerpt,
    SourceLocator,
    SourceRef,
)
from pyknora.devtools.compat.enums import GrantLevel
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.devtools.fakes.faults import FaultInjector
from pyknora.devtools.fakes.store import InMemoryIndexStore, StoredChunk


class FakeContentReader:
    """Deterministic Fake implementing ContentReader with real-time re-authorization."""

    def __init__(
        self,
        authz: FakeAuthzPort,
        store: InMemoryIndexStore | None = None,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self._authz = authz
        self._store = store or InMemoryIndexStore()
        self._faults = fault_injector or FaultInjector()
        # (workspace_id, kb_id, document_id) -> active version_id
        self._active_versions: dict[tuple[UUID, UUID, UUID], UUID] = {}

    def register_active_version(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        document_id: UUID,
        version_id: UUID,
    ) -> None:
        self._active_versions[(workspace_id, kb_id, document_id)] = version_id

    def deactivate_document(self, workspace_id: UUID, kb_id: UUID, document_id: UUID) -> None:
        self._active_versions.pop((workspace_id, kb_id, document_id), None)

    def register_chunk(
        self,
        ref: SourceRef,
        *,
        title: str,
        text: str,
        locator: SourceLocator,
    ) -> None:
        self._store.put_chunk(StoredChunk(ref=ref, title=title, text=text, locator=locator))

    async def active_scope(
        self,
        scope: AuthorizedScope,
        tx: Any = None,
    ) -> ActiveScope:
        del tx
        self._faults.maybe_trigger("ContentReader", "active_scope")
        allowed_kbs = set(scope.kb_ids)
        ws_id = scope.context.workspace_id
        active_ids = frozenset(
            ver_id
            for (w_id, kb_id, _doc_id), ver_id in self._active_versions.items()
            if w_id == ws_id and kb_id in allowed_kbs
        )
        return ActiveScope(scope=scope, active_version_ids=active_ids)

    async def get_excerpt(
        self,
        ctx: AuthContext,
        source_ref: SourceRef,
        *,
        quote_hash: str | None = None,
    ) -> SourceExcerpt:
        del quote_hash  # Fake 不做内容复核，签名与真实实现保持一致。
        self._faults.maybe_trigger("ContentReader", "get_excerpt")
        if source_ref.workspace_id != ctx.workspace_id:
            raise DomainError("FORBIDDEN", "Source belongs to another workspace.")
        await self._authz.require_kbs(ctx, [source_ref.kb_id], GrantLevel.READ)
        active_ver = self._active_versions.get(
            (source_ref.workspace_id, source_ref.kb_id, source_ref.document_id)
        )
        if active_ver != source_ref.version_id:
            raise DomainError(
                "VERSION_UNAVAILABLE",
                "Referenced document version is no longer active.",
            )
        chunk = self._store.get_chunk(
            source_ref.workspace_id, source_ref.version_id, source_ref.chunk_id
        )
        if chunk is None:
            raise DomainError("NOT_FOUND", "Referenced chunk not found.")
        return SourceExcerpt(
            ref=chunk.ref,
            title=chunk.title,
            locator=chunk.locator,
            text=chunk.text,
            highlight_ranges=[],
        )
