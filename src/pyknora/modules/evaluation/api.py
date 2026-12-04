"""评测接口（占位）：管理员可触发，但本轮固定返回「未实现」。

真实评测会批量调用入库与问答接口并计算指标，属于后续评测轮。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from pyknora.contracts.common import ApiResponse
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext
from pyknora.modules.evaluation.schemas import EvalRunReport
from pyknora.shared.web.dependencies import require_admin, require_csrf

router = APIRouter(prefix="/workspaces/{workspace_id}/evaluation", tags=["evaluation"])


class EvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 评测集名称；占位阶段只做形状校验，不读取任何文件。
    eval_set: str = Field(min_length=1, max_length=128)


@router.post(
    "/runs",
    response_model=ApiResponse[EvalRunReport],
    dependencies=[Depends(require_csrf)],
)
async def create_run(
    body: EvalRunRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
) -> ApiResponse[EvalRunReport]:
    """触发一次评测（占位）：仅管理员可用，固定返回 501。"""
    del body, request, ctx
    raise DomainError(ErrorCode.NOT_IMPLEMENTED, "评测尚未实现：本轮只提供占位入口。")
