"""执行预算、运行终态、审计事件与取消视图。"""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.common import Time
from pyknora.contracts.enums import AuditOutcome, RunKind, RunStatus
from pyknora.contracts.errors import FailureView


class ExecutionBudget(BaseModel):
    deadline_at: Time
    remaining_steps: int
    remaining_tokens: int
    remaining_calls: int


class ExecutionContext(BaseModel):
    auth: AuthContext
    run_id: uuid.UUID
    budget: ExecutionBudget
    # attempt 属于 B 域的 AttemptRef（contracts/knowledge.py，B-01 落点），阶段 1 先占位。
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
