"""/runs、/audit-events 的 HTTP 控制器。

W = /workspaces/{workspace_id}；运行详情 ADM 或本人发起者可见，审计列表仅
ADM 可见，支持按 run_id / action / 时间区间（起始包含、结束不包含）筛选。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from pyknora.contracts.common import ApiResponse, Page
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.runtime import AuditEventView, RunView
from pyknora.modules.runtime.service import RuntimeControlService
from pyknora.shared.web.dependencies import current_context, page_params, require_admin
from pyknora.shared.web.pagination import PageRequest
from pyknora.shared.web.request_context import request_id_of

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["runs"])


def get_runtime_control(request: Request) -> RuntimeControlService:
    return request.app.state.container.runtime_control


@router.get("/runs/{run_id}", response_model=ApiResponse[RunView])
async def get_run(
    request: Request,
    run_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(current_context)],
    service: Annotated[RuntimeControlService, Depends(get_runtime_control)],
) -> ApiResponse[RunView]:
    result = await service.get_run(ctx, run_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get("/audit-events", response_model=ApiResponse[Page[AuditEventView]])
async def list_audit_events(
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[RuntimeControlService, Depends(get_runtime_control)],
    page: Annotated[PageRequest, Depends(page_params)],
    run_id: uuid.UUID | None = None,
    action: str | None = None,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
) -> ApiResponse[Page[AuditEventView]]:
    result = await service.list_audit_events(
        ctx, page.limit, page.cursor, run_id, action, from_at, to_at
    )
    return ApiResponse(data=result, request_id=request_id_of(request))
