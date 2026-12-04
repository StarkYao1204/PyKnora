"""审计写入器：字段透传与失败吞掉（审计是旁路，不影响主流程）。"""

from __future__ import annotations

import uuid

from pyknora.app.audit import BestEffortAudit
from pyknora.contracts.enums import ActorType, AuditOutcome
from pyknora.contracts.identity import AuthContext


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


class _CapturingRun:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def audit(self, event, tx=None) -> None:
        del tx
        self.events.append(event)


class _BrokenRun:
    async def audit(self, event, tx=None) -> None:
        del event, tx
        raise RuntimeError("审计库不可用")


async def test_best_effort_passes_fields_through() -> None:
    run = _CapturingRun()
    ctx = _ctx()
    target = uuid.uuid4()
    await BestEffortAudit(run).record(
        ctx,
        "KB_DELETED",
        AuditOutcome.SUCCESS,
        target_type="KNOWLEDGE_BASE",
        target_id=target,
        reason_code=None,
    )
    assert len(run.events) == 1
    event = run.events[0]
    assert event.action == "KB_DELETED"
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.target_type == "KNOWLEDGE_BASE"
    assert event.target_id == target
    assert event.context is ctx


async def test_best_effort_swallows_audit_failures() -> None:
    # 不抛出即通过：审计失败不能影响业务。
    await BestEffortAudit(_BrokenRun()).record(
        _ctx(), "LOGIN_FAILED", AuditOutcome.DENIED, target_type="USER"
    )
