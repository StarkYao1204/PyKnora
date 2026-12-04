"""/model-configs 与 probe/activation 的 HTTP 控制器。

W = /workspaces/{workspace_id}；配置的增删、探测与启用均要求 WORKSPACE_ADMIN
并校验 CSRF。model_type 用路径参数按枚举校验。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from pyknora.contracts.common import Ack, ApiResponse, Page
from pyknora.contracts.enums import GrantLevel, ModelType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.models import (
    EffectiveModelConfigsView,
    ModelConfigInput,
    ModelConfigSlotsView,
    ModelConfigView,
    ProbeResult,
)
from pyknora.contracts.retrieval import IndexBuildSettings, IndexRebuildPlan
from pyknora.modules.models.config.schemas import ChatModelOption
from pyknora.modules.models.config.service import ModelConfigService
from pyknora.shared.web.dependencies import (
    current_context,
    page_params,
    require_admin,
    require_csrf,
)
from pyknora.shared.web.pagination import PageRequest
from pyknora.shared.web.request_context import request_id_of

router = APIRouter(prefix="/workspaces/{workspace_id}/model-configs", tags=["model-configs"])


def get_model_config(request: Request) -> ModelConfigService:
    return request.app.state.container.model_config_service


@router.get("", response_model=ApiResponse[ModelConfigSlotsView])
async def list_slots(
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
) -> ApiResponse[ModelConfigSlotsView]:
    result = await service.list_slots(ctx)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get("/effective", response_model=ApiResponse[EffectiveModelConfigsView])
async def effective_configs(
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
) -> ApiResponse[EffectiveModelConfigsView]:
    """模型生效视图：来源（env/db）、配置详情、探测与索引一致性。"""
    result = await service.effective_configs(ctx)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get("/{model_type}/versions", response_model=ApiResponse[Page[ModelConfigView]])
async def list_versions(
    request: Request,
    model_type: ModelType,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    page: Annotated[PageRequest, Depends(page_params)],
) -> ApiResponse[Page[ModelConfigView]]:
    result = await service.list_versions(ctx, model_type, page.limit, page.cursor)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{model_type}/versions",
    response_model=ApiResponse[ModelConfigView],
    status_code=201,
)
async def create_version(
    request: Request,
    model_type: ModelType,
    body: ModelConfigInput,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[ModelConfigView]:
    result = await service.create_draft(ctx, model_type, body)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.get(
    "/{model_type}/versions/{model_config_id}",
    response_model=ApiResponse[ModelConfigView],
)
async def get_version(
    request: Request,
    model_type: ModelType,
    model_config_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
) -> ApiResponse[ModelConfigView]:
    result = await service.get_version(ctx, model_type, model_config_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.delete("/{model_type}/versions/{model_config_id}", response_model=ApiResponse[Ack])
async def delete_version(
    request: Request,
    model_type: ModelType,
    model_config_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await service.delete_version(ctx, model_type, model_config_id)
    return ApiResponse(data=Ack(), request_id=request_id_of(request))


@router.post(
    "/{model_type}/versions/{model_config_id}/probe",
    response_model=ApiResponse[ProbeResult],
)
async def probe(
    request: Request,
    model_type: ModelType,
    model_config_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[ProbeResult]:
    result = await service.probe(ctx, model_type, model_config_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/{model_type}/versions/{model_config_id}/activation",
    response_model=ApiResponse[ModelConfigView],
)
async def activate(
    request: Request,
    model_type: ModelType,
    model_config_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[ModelConfigView]:
    result = await service.activate(ctx, model_type, model_config_id)
    return ApiResponse(data=result, request_id=request_id_of(request))


class SlotReadiness(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_type: str
    ready: bool
    source: str
    provider: str | None = None
    model_name: str | None = None


class ModelReadinessView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ready: bool
    can_manage_all: bool
    can_switch_chat: bool
    slots: list[SlotReadiness]


class SwitchEmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kb_id: uuid.UUID
    settings: IndexBuildSettings | None = None


@router.post(
    "/EMBEDDING/{model_config_id}/switch",
    response_model=ApiResponse[IndexRebuildPlan],
    dependencies=[Depends(require_csrf)],
)
async def switch_embedding_config(
    request: Request,
    model_config_id: uuid.UUID,
    body: SwitchEmbeddingRequest,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
) -> ApiResponse[IndexRebuildPlan]:
    """切换 Embedding 配置：必须走索引重建并切换，绝不直接激活破坏现有索引。"""
    container = request.app.state.container
    await service.get_version(ctx, ModelType.EMBEDDING, model_config_id)
    await container.authz.require_kbs(ctx, [body.kb_id], GrantLevel.MANAGE)
    settings = body.settings or (await container.retrieval_settings.get(ctx.workspace_id)).index
    target = settings.model_copy(update={"embedding_config_id": model_config_id})
    plan = await container.index_rebuild.start(ctx, body.kb_id, target)
    return ApiResponse(data=plan, request_id=request_id_of(request))


@router.get("/readiness", response_model=ApiResponse[ModelReadinessView])
async def check_model_readiness(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> ApiResponse[ModelReadinessView]:
    """前端启动就绪检测：检查 CHAT / EMBEDDING / RERANK 是否已有 DB 或 .env 可用配置。"""
    container = request.app.state.container
    slots: list[SlotReadiness] = []
    ready_map: dict[ModelType, bool] = {}
    for mt in (ModelType.CHAT, ModelType.EMBEDDING, ModelType.RERANK):
        try:
            rt = await container.model_config.get_runtime(ctx.workspace_id, mt, None)
            src = "env" if rt.config_version == 0 else "db"
            slots.append(
                SlotReadiness(
                    model_type=mt.value,
                    ready=True,
                    source=src,
                    provider=rt.provider,
                    model_name=rt.model_name,
                )
            )
            ready_map[mt] = True
        except Exception:
            slots.append(SlotReadiness(model_type=mt.value, ready=False, source="none"))
            ready_map[mt] = False

    overall_ready = ready_map[ModelType.CHAT] and ready_map[ModelType.EMBEDDING]
    return ApiResponse(
        data=ModelReadinessView(
            ready=overall_ready,
            can_manage_all=ctx.role == Role.WORKSPACE_ADMIN,
            # 切换工作区的 CHAT 模型会影响所有成员，仅管理员可做。
            can_switch_chat=ctx.role == Role.WORKSPACE_ADMIN,
            slots=slots,
        ),
        request_id=request_id_of(request),
    )


@router.get("/CHAT/options", response_model=ApiResponse[Page[ChatModelOption]])
async def list_chat_options(
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
    page: Annotated[PageRequest, Depends(page_params)],
) -> ApiResponse[Page[ChatModelOption]]:
    result = await service.list_chat_options(ctx, page.limit, page.cursor)
    return ApiResponse(data=result, request_id=request_id_of(request))


@router.post(
    "/CHAT/switch/{model_config_id}",
    response_model=ApiResponse[ModelConfigView],
    dependencies=[Depends(require_csrf)],
)
async def switch_chat_model(
    request: Request,
    model_config_id: uuid.UUID,
    ctx: Annotated[AuthContext, Depends(require_admin)],
    service: Annotated[ModelConfigService, Depends(get_model_config)],
) -> ApiResponse[ModelConfigView]:
    """切换工作区生效的 CHAT 模型：仅管理员（会影响工作区全部成员）。"""
    result = await service.switch_chat(ctx, model_config_id)
    return ApiResponse(data=result, request_id=request_id_of(request))
