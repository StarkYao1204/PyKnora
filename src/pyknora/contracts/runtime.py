"""M7 运行控制与安全审计的契约：执行预算、运行记录、审计事件、取消信号，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from pyknora.contracts.common import Time
from pyknora.contracts.enums import AuditOutcome, RunKind, RunStatus
from pyknora.contracts.errors import FailureView
from pyknora.contracts.identity import AuthContext


class ExecutionBudget(BaseModel):
    deadline_at: Time
    remaining_steps: int
    remaining_tokens: int
    remaining_calls: int


class ExecutionContext(BaseModel):
    auth: AuthContext
    run_id: uuid.UUID
    budget: ExecutionBudget
    # attempt 属于 knowledge 模块的 AttemptRef（contracts/knowledge.py），统一前先占位。
    attempt: object | None = None


class RunStartSpec(BaseModel):
    context: AuthContext
    kind: RunKind
    target_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None


class RunOutcome(BaseModel):
    status: RunStatus
    failure: FailureView | None = None


class RunView(BaseModel):
    run_id: uuid.UUID
    request_id: uuid.UUID
    workspace_id: uuid.UUID
    kind: RunKind
    status: RunStatus
    target_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    started_at: Time
    finished_at: Time | None = None
    failure: FailureView | None = None


class CancelView(BaseModel):
    run_id: uuid.UUID
    status: RunStatus
    cancel_requested: bool


class AuditEventInput(BaseModel):
    context: AuthContext
    action: str
    outcome: AuditOutcome
    target_type: str
    target_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    reason_code: str | None = None


class AuditEventView(BaseModel):
    audit_id: uuid.UUID
    workspace_id: uuid.UUID
    actor_id: uuid.UUID
    request_id: uuid.UUID
    created_at: Time
    action: str
    outcome: AuditOutcome
    target_type: str
    target_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    reason_code: str | None = None


class CancelSignal(Protocol):
    """与已落库取消意图一致的进程内信号。"""

    def is_cancelled(self) -> bool: ...

    async def wait(self) -> None: ...


@runtime_checkable
class AuditPort(Protocol):
    """审计写入端口：模块侧只依赖本协议，实现由装配层注入且尽力而为。"""

    def record(
        self,
        ctx: AuthContext,
        action: str,
        outcome: AuditOutcome,
        *,
        target_type: str,
        target_id: uuid.UUID | None = None,
        run_id: uuid.UUID | None = None,
        reason_code: str | None = None,
    ) -> Awaitable[None]: ...


@runtime_checkable
class RunPort(Protocol):
    def start(self, spec: RunStartSpec, tx: object | None = None) -> Awaitable[RunView]: ...

    def finish(
        self,
        ctx: AuthContext,
        run_id: uuid.UUID,
        outcome: RunOutcome,
        tx: object | None = None,
    ) -> Awaitable[RunView]: ...

    def cancel_requested(self, ctx: AuthContext, run_id: uuid.UUID) -> Awaitable[bool]: ...

    def audit(self, event: AuditEventInput, tx: object | None = None) -> Awaitable[None]: ...
