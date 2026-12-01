"""运行链路追踪。

用 contextvars 跨异步边界传播 request_id 与 run_id，供日志绑定与审计关联。
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

_request_id_var: ContextVar[uuid.UUID | None] = ContextVar("request_id", default=None)
_run_id_var: ContextVar[uuid.UUID | None] = ContextVar("run_id", default=None)


def set_request_id(request_id: uuid.UUID) -> None:
    _request_id_var.set(request_id)


def get_request_id() -> uuid.UUID | None:
    return _request_id_var.get()


def set_run_id(run_id: uuid.UUID) -> None:
    _run_id_var.set(run_id)


def get_run_id() -> uuid.UUID | None:
    return _run_id_var.get()
