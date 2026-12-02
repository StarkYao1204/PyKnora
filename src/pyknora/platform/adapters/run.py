"""RunPort 实现：运行唯一终态、取消意图与脱敏审计。

finish 用条件更新（WHERE status=RUNNING）保证并发下只有一次终结生效；取消
只记录意图，不直接改终态；审计按 AuditEventView 字段白名单落库。
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.enums import RunKind, RunStatus
from pyknora.contracts.errors import FailureView
from pyknora.contracts.runtime import AuditEventInput, RunOutcome, RunStartSpec, RunView
from pyknora.platform.runtime_control.models import AuditEvent, Run
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.web.errors import invalid_request, invalid_state, not_found

_AUDIT_ACTION_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def _validate_audit_action(action: str) -> None:
    """审计动作按 UPPER_SNAKE_CASE 白名单校验，防止塞入任意文本或敏感数据。"""
    if not _AUDIT_ACTION_PATTERN.fullmatch(action):
        raise invalid_request("审计动作标识不合法。")


class RunAdapter:
    def __init__(self, session_factory: sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def _session(self, tx: Transaction | None) -> AsyncIterator[AsyncSession]:
        if tx is not None:
            yield tx.session
        else:
            session = self._session_factory()
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    async def start(self, spec: RunStartSpec, tx: Transaction | None = None) -> RunView:
        async with self._session(tx) as session:
            run = Run(
                run_id=uuid.uuid4(),
                request_id=spec.context.request_id,
                workspace_id=spec.context.workspace_id,
                kind=spec.kind.value,
                status=RunStatus.RUNNING.value,
                target_id=spec.target_id,
                session_id=spec.session_id,
                actor_id=spec.context.actor_id,
                actor_type=spec.context.actor_type.value,
                started_at=datetime.now(UTC),
            )
            session.add(run)
            await session.flush()
            return self._to_view(run)

    async def finish(
        self,
        ctx: AuthContext,
        run_id: uuid.UUID,
        outcome: RunOutcome,
        tx: Transaction | None = None,
    ) -> RunView:
        async with self._session(tx) as session:
            result = await session.execute(
                update(Run)
                .where(
                    Run.run_id == run_id,
                    Run.workspace_id == ctx.workspace_id,
                    Run.status == RunStatus.RUNNING.value,
                )
                .values(
                    status=outcome.status.value,
                    finished_at=datetime.now(UTC),
                    failure=outcome.failure.model_dump(mode="json", exclude_none=True)
                    if outcome.failure
                    else None,
                )
            )
            if result.rowcount == 0:
                raise invalid_state("运行不存在或已终结。")
            run = await session.get(Run, run_id)
            if run is None:
                raise not_found("运行不存在。")
            return self._to_view(run)

    async def cancel_requested(self, ctx: AuthContext, run_id: uuid.UUID) -> bool:
        async with self._session(None) as session:
            result = await session.execute(
                update(Run)
                .where(Run.run_id == run_id, Run.workspace_id == ctx.workspace_id)
                .values(cancel_requested_at=datetime.now(UTC))
            )
            return result.rowcount > 0

    async def audit(
        self, event: AuditEventInput, tx: Transaction | None = None
    ) -> None:
        _validate_audit_action(event.action)
        async with self._session(tx) as session:
            audit = AuditEvent(
                audit_id=uuid.uuid4(),
                workspace_id=event.context.workspace_id,
                actor_id=event.context.actor_id,
                request_id=event.context.request_id,
                action=event.action,
                outcome=event.outcome.value,
                target_type=event.target_type,
                target_id=event.target_id,
                run_id=event.run_id,
                reason_code=event.reason_code,
            )
            session.add(audit)
            await session.flush()

    @staticmethod
    def _to_view(run: Run) -> RunView:
        return RunView(
            run_id=run.run_id,
            request_id=run.request_id,
            workspace_id=run.workspace_id,
            kind=RunKind(run.kind),
            status=RunStatus(run.status),
            target_id=run.target_id,
            session_id=run.session_id,
            started_at=run.started_at,
            finished_at=run.finished_at,
            failure=FailureView.model_validate(run.failure) if run.failure else None,
        )
