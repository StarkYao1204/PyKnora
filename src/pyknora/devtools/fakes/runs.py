"""Deterministic in-memory FakeRunPort aligned with RunPort protocol."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid5

from pyknora.devtools.compat.clock import FakeClock
from pyknora.devtools.compat.dtos import (
    AuditEventInput,
    AuditEventView,
    AuthContext,
    RunOutcome,
    RunStartSpec,
    RunView,
)
from pyknora.devtools.compat.enums import TERMINAL_RUN_STATUSES, RunStatus
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector

_RUN_NS = UUID("6b9f6e30-2a4f-4a7b-9e77-000000000002")
_AUDIT_NS = UUID("6b9f6e30-2a4f-4a7b-9e77-000000000003")


class FakeRunPort:
    """Deterministic Fake implementing RunPort with conditional single-terminal updates."""

    def __init__(
        self,
        clock: FakeClock | None = None,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self._clock = clock or FakeClock()
        self._faults = fault_injector or FaultInjector()
        self._runs: dict[UUID, RunView] = {}
        self._cancel_requested: set[UUID] = set()
        self._audits: list[AuditEventView] = []
        self._run_seq = 0
        self._audit_seq = 0

    def request_cancel(self, workspace_id: UUID, run_id: UUID) -> RunView:
        run = self._runs.get(run_id)
        if run is None or run.workspace_id != workspace_id:
            raise DomainError("FORBIDDEN", "Run is not accessible in workspace.")
        self._cancel_requested.add(run_id)
        return run

    def get_run(self, workspace_id: UUID, run_id: UUID) -> RunView:
        run = self._runs.get(run_id)
        if run is None or run.workspace_id != workspace_id:
            raise DomainError("FORBIDDEN", "Run is not accessible in workspace.")
        return run

    def list_audits(self, workspace_id: UUID) -> list[AuditEventView]:
        return [a for a in self._audits if a.workspace_id == workspace_id]

    async def start(
        self,
        spec: RunStartSpec,
        tx: Any = None,
    ) -> RunView:
        del tx
        self._faults.maybe_trigger("RunPort", "start")
        self._run_seq += 1
        run_id = uuid5(
            _RUN_NS, f"{spec.context.workspace_id}:{spec.kind.value}:{self._run_seq}"
        )
        view = RunView(
            run_id=run_id,
            request_id=spec.context.request_id,
            workspace_id=spec.context.workspace_id,
            kind=spec.kind,
            status=RunStatus.RUNNING,
            target_id=spec.target_id,
            session_id=spec.session_id,
            started_at=self._clock.now(),
            finished_at=None,
            failure=None,
        )
        self._runs[run_id] = view
        return view

    async def finish(
        self,
        ctx: AuthContext,
        run_id: UUID,
        outcome: RunOutcome,
        tx: Any = None,
    ) -> RunView:
        del tx
        self._faults.maybe_trigger("RunPort", "finish")
        existing = self._runs.get(run_id)
        if existing is None or existing.workspace_id != ctx.workspace_id:
            raise DomainError("FORBIDDEN", "Run is not accessible in workspace.")
        # Conditional update: first terminal state wins; subsequent calls return existing terminal.
        if existing.status in TERMINAL_RUN_STATUSES:
            return existing
        updated = existing.model_copy(
            update={
                "status": outcome.status,
                "finished_at": self._clock.now(),
                "failure": outcome.failure,
            }
        )
        self._runs[run_id] = updated
        return updated

    async def cancel_requested(
        self,
        ctx: AuthContext,
        run_id: UUID,
    ) -> bool:
        self._faults.maybe_trigger("RunPort", "cancel_requested")
        existing = self._runs.get(run_id)
        if existing is None or existing.workspace_id != ctx.workspace_id:
            raise DomainError("FORBIDDEN", "Run is not accessible in workspace.")
        return run_id in self._cancel_requested

    async def audit(
        self,
        event: AuditEventInput,
        tx: Any = None,
    ) -> None:
        del tx
        self._faults.maybe_trigger("RunPort", "audit")
        self._audit_seq += 1
        audit_id = uuid5(
            _AUDIT_NS,
            f"{event.context.workspace_id}:{event.action}:{self._audit_seq}",
        )
        self._audits.append(
            AuditEventView(
                audit_id=audit_id,
                workspace_id=event.context.workspace_id,
                actor_id=event.context.actor_id,
                request_id=event.context.request_id,
                action=event.action,
                outcome=event.outcome,
                target_type=event.target_type,
                target_id=event.target_id,
                run_id=event.run_id,
                reason_code=event.reason_code,
                created_at=self._clock.now(),
            )
        )
