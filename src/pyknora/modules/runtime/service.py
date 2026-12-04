"""运行查询与审计查询。

唯一终态与取消意图由 RunPort（adapters/run.py）负责，本层专注 HTTP
查询：运行详情（ADM 或本人发起者可见）、审计分页（仅 ADM）。审计 action 的
白名单校验在 RunPort.audit 落库前完成，这里只做脱敏视图透出。
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Page
from pyknora.contracts.enums import AuditOutcome, Role, RunKind, RunStatus
from pyknora.contracts.errors import FailureView
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.runtime import AuditEventView, RunView
from pyknora.modules.runtime.models import AuditEvent, Run
from pyknora.modules.runtime.repository import (
    AuditEventRepository,
    RunRepository,
)
from pyknora.shared.web.errors import forbidden, not_found


def _failure_view(raw: object) -> FailureView | None:
    """容错反序列化：历史/异常 failure 缺字段时补默认值，避免运行详情 500。"""
    if not raw:
        return None
    if not isinstance(raw, dict):
        return FailureView(code="UNKNOWN", message="运行失败。", retryable=False)
    return FailureView(
        code=str(raw.get("code") or "UNKNOWN"),
        message=str(raw.get("message") or "运行失败。"),
        retryable=bool(raw.get("retryable", False)),
        details=raw.get("details") if isinstance(raw.get("details"), dict) else None,
        page_no=raw.get("page_no") if isinstance(raw.get("page_no"), int) else None,
    )


def _to_run_view(run: Run) -> RunView:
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
        failure=_failure_view(run.failure),
    )


def _to_audit_view(event: AuditEvent) -> AuditEventView:
    return AuditEventView(
        audit_id=event.audit_id,
        workspace_id=event.workspace_id,
        actor_id=event.actor_id,
        request_id=event.request_id,
        created_at=event.created_at,
        action=event.action,
        outcome=AuditOutcome(event.outcome),
        target_type=event.target_type,
        target_id=event.target_id,
        run_id=event.run_id,
        reason_code=event.reason_code,
    )


class RuntimeControlService:
    def __init__(self, session_factory: sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._runs = RunRepository()
        self._audits = AuditEventRepository()

    @asynccontextmanager
    async def _tx(self):
        session = self._session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    def _require_admin(self, ctx: AuthContext) -> None:
        if ctx.role != Role.WORKSPACE_ADMIN:
            raise forbidden()

    async def get_run(self, ctx: AuthContext, run_id: uuid.UUID) -> RunView:
        async with self._tx() as session:
            run = await self._runs.get(session, ctx.workspace_id, run_id)
            if run is None:
                raise not_found()
            if run.actor_id != ctx.actor_id and ctx.role != Role.WORKSPACE_ADMIN:
                raise forbidden()
        return _to_run_view(run)

    async def recover_stale_runs(self) -> int:
        """启动崩溃恢复：遗留的 RUNNING 运行收敛为 FAILED（Q17 A，单实例口径）。"""
        async with self._tx() as session:
            result = await session.execute(
                update(Run)
                .where(Run.status == RunStatus.RUNNING.value)
                .values(
                    status=RunStatus.FAILED.value,
                    finished_at=datetime.now(UTC),
                    failure={
                        "code": "CRASHED",
                        "message": "服务重启，运行被中断。",
                        "retryable": False,
                    },
                )
            )
            return result.rowcount or 0

    async def list_audit_events(
        self,
        ctx: AuthContext,
        limit: int,
        cursor: str | None,
        run_id: uuid.UUID | None,
        action: str | None,
        from_at: datetime | None,
        to_at: datetime | None,
    ) -> Page[AuditEventView]:
        self._require_admin(ctx)
        async with self._tx() as session:
            rows, next_cursor = await self._audits.list_page(
                session, ctx.workspace_id, limit, cursor, run_id, action, from_at, to_at
            )
        return Page(items=[_to_audit_view(e) for e in rows], next_cursor=next_cursor)
