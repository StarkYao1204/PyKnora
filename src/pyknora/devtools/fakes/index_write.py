"""Deterministic in-memory FakeIndexWritePort aligned with IndexWritePort protocol."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from pyknora.devtools.compat.dtos import (
    AttemptRef,
    EmbeddingMigrationPlan,
    SearchEntry,
    VersionRef,
)
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector
from pyknora.devtools.fakes.store import InMemoryIndexStore


class FakeIndexWritePort:
    """Deterministic Fake implementing IndexWritePort with attempt & stable-key idempotency."""

    def __init__(
        self,
        store: InMemoryIndexStore | None = None,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self._store = store or InMemoryIndexStore()
        self._faults = fault_injector or FaultInjector()

    @property
    def store(self) -> InMemoryIndexStore:
        return self._store

    def set_valid_attempt(self, attempt: AttemptRef) -> None:
        self._store.valid_attempts.add((attempt.workspace_id, attempt.job_id, attempt.attempt_no))

    def invalidate_attempt(self, attempt: AttemptRef) -> None:
        self._store.valid_attempts.discard(
            (attempt.workspace_id, attempt.job_id, attempt.attempt_no)
        )

    def query_entries(
        self,
        *,
        workspace_id: UUID | None = None,
        version_id: UUID | None = None,
        embedding_config_id: UUID | None = None,
    ) -> list[SearchEntry]:
        return self._store.list_entries(
            workspace_id=workspace_id,
            version_id=version_id,
            embedding_config_id=embedding_config_id,
        )

    async def upsert_pending(
        self,
        attempt: AttemptRef,
        generation_id: UUID,
        entries: Sequence[SearchEntry],
        tx: Any,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> int:
        del tx, generation_id
        self._faults.maybe_trigger("IndexWritePort", "upsert_pending")
        if (attempt.workspace_id, attempt.job_id, attempt.attempt_no) not in (
            self._store.valid_attempts
        ):
            raise DomainError("INVALID_STATE", "Ingestion attempt is stale or invalidated.")

        for entry in entries:
            if entry.ref.workspace_id != attempt.workspace_id:
                raise DomainError("FORBIDDEN", "SearchEntry workspace mismatch.")
            if migration_plan is not None:
                if migration_plan.workspace_id != attempt.workspace_id:
                    raise DomainError("FORBIDDEN", "Migration plan workspace mismatch.")
                if entry.embedding_config_id != migration_plan.to_config_id:
                    raise DomainError(
                        "INVALID_STATE",
                        "Migration entry does not match target embedding_config_id.",
                    )
            self._store.upsert_entry(entry)
        return len(entries)

    async def delete_version(
        self,
        ref: VersionRef,
        tx: Any,
        generation_id: UUID | None = None,
    ) -> int:
        del tx, generation_id
        self._faults.maybe_trigger("IndexWritePort", "delete_version")
        return self._store.delete_version_entries(ref.workspace_id, ref.version_id)
