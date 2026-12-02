"""运行与审计证据快照的单测。

验证 evidence._snapshot 对 runs / audit_events 的总数与分组计数正确，
与 evidence 命令导出的 db_snapshot.json 结构一致。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pyknora.modules.identity.tenancy.models import Workspace
from pyknora.modules.runtime.evidence import _snapshot
from pyknora.modules.runtime.models import AuditEvent, Run


async def test_snapshot_counts(session_factory) -> None:
    ws = uuid.uuid4()
    async with session_factory() as session:
        session.add(Workspace(workspace_id=ws, name="ws"))
        session.add(
            Run(
                run_id=uuid.uuid4(),
                request_id=uuid.uuid4(),
                workspace_id=ws,
                kind="INGEST",
                status="COMPLETED",
                actor_id=uuid.uuid4(),
                actor_type="USER",
                started_at=datetime.now(UTC),
            )
        )
        session.add(
            Run(
                run_id=uuid.uuid4(),
                request_id=uuid.uuid4(),
                workspace_id=ws,
                kind="MIGRATION",
                status="RUNNING",
                actor_id=uuid.uuid4(),
                actor_type="USER",
                started_at=datetime.now(UTC),
            )
        )
        session.add(
            AuditEvent(
                audit_id=uuid.uuid4(),
                workspace_id=ws,
                actor_id=uuid.uuid4(),
                request_id=uuid.uuid4(),
                action="KB_GRANTED",
                outcome="SUCCESS",
                target_type="KB_GRANT",
            )
        )
        session.add(
            AuditEvent(
                audit_id=uuid.uuid4(),
                workspace_id=ws,
                actor_id=uuid.uuid4(),
                request_id=uuid.uuid4(),
                action="KB_REVOKED",
                outcome="DENIED",
                target_type="KB_GRANT",
            )
        )
        await session.commit()

    async with session_factory() as session:
        snapshot = await _snapshot(session)

    assert snapshot["runs"]["total"] == 2
    assert snapshot["runs"]["by_status"] == {"COMPLETED": 1, "RUNNING": 1}
    assert snapshot["runs"]["by_kind"] == {"INGEST": 1, "MIGRATION": 1}
    assert snapshot["audit_events"]["total"] == 2
    assert snapshot["audit_events"]["by_action"] == {"KB_GRANTED": 1, "KB_REVOKED": 1}
    assert snapshot["audit_events"]["by_outcome"] == {"SUCCESS": 1, "DENIED": 1}


async def test_snapshot_empty(session_factory) -> None:
    async with session_factory() as session:
        snapshot = await _snapshot(session)

    assert snapshot["runs"]["total"] == 0
    assert snapshot["runs"]["by_status"] == {}
    assert snapshot["runs"]["by_kind"] == {}
    assert snapshot["audit_events"]["total"] == 0
    assert snapshot["audit_events"]["by_action"] == {}
    assert snapshot["audit_events"]["by_outcome"] == {}
