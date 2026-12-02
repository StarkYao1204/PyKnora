"""RunPort 实现：唯一终态与取消意图。"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.enums import ActorType, AuditOutcome, RunKind, RunStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.runtime import AuditEventInput, RunOutcome, RunStartSpec


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        role=None,
        auth_session_id=None,
    )


async def test_start_creates_running_run(run_port) -> None:
    spec = RunStartSpec(context=_ctx(), kind=RunKind.INGEST)
    view = await run_port.start(spec)
    assert view.status == RunStatus.RUNNING
    assert view.finished_at is None


async def test_finish_transitions_to_terminal(run_port) -> None:
    ctx = _ctx()
    started = await run_port.start(RunStartSpec(context=ctx, kind=RunKind.INGEST))
    finished = await run_port.finish(
        ctx, started.run_id, RunOutcome(status=RunStatus.COMPLETED)
    )
    assert finished.status == RunStatus.COMPLETED
    assert finished.finished_at is not None


async def test_finish_twice_rejected(run_port) -> None:
    ctx = _ctx()
    started = await run_port.start(RunStartSpec(context=ctx, kind=RunKind.INGEST))
    await run_port.finish(ctx, started.run_id, RunOutcome(status=RunStatus.COMPLETED))
    with pytest.raises(DomainError):
        await run_port.finish(ctx, started.run_id, RunOutcome(status=RunStatus.FAILED))


async def test_finish_cross_workspace_rejected(run_port) -> None:
    ctx = _ctx()
    started = await run_port.start(RunStartSpec(context=ctx, kind=RunKind.INGEST))
    other_ctx = _ctx()  # 不同 workspace_id
    with pytest.raises(DomainError):
        await run_port.finish(
            other_ctx, started.run_id, RunOutcome(status=RunStatus.COMPLETED)
        )


async def test_cancel_requested_records_intent(run_port) -> None:
    ctx = _ctx()
    started = await run_port.start(RunStartSpec(context=ctx, kind=RunKind.INGEST))
    assert await run_port.cancel_requested(ctx, started.run_id) is True


async def test_audit_accepts_valid_action(run_port) -> None:
    ctx = _ctx()
    event = AuditEventInput(
        context=ctx,
        action="MEMBER_ADDED",
        outcome=AuditOutcome.SUCCESS,
        target_type="MEMBER",
    )
    await run_port.audit(event)  # 合法动作不抛异常


async def test_audit_rejects_invalid_action(run_port) -> None:
    ctx = _ctx()
    event = AuditEventInput(
        context=ctx,
        action="some sensitive text with spaces",
        outcome=AuditOutcome.SUCCESS,
        target_type="MEMBER",
    )
    with pytest.raises(DomainError) as exc:
        await run_port.audit(event)
    assert exc.value.code == "INVALID_REQUEST"
