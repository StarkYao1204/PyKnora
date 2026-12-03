"""授权知识问答 HTTP 路由（检索 → 证据校验 → Chat 模型生成答复）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
Chat 模型由 ``ChatProvider`` 通过 LangChain ``init_chat_model`` 统一初始化，
支持从 ``.env`` 开箱即用或由管理员/用户按工作区配置。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from pyknora.contracts.enums import GrantLevel
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.retrieval import Evidence
from pyknora.shared.web.dependencies import current_context, get_authz

router = APIRouter(prefix="/workspaces/{workspace_id}/qa", tags=["qa"])

_SYSTEM_PROMPT = (
    "你是 PyKnora 企业可信知识问答助手。请严格仅依据下方提供的授权参考证据回答用户问题，"
    "并在回答中用 [1]、[2] 等标注引用来源；若证据不足以回答，请明确说明“当前授权知识库中未找到足够依据”。"
)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[uuid.UUID] = Field(min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=50)


class AskResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    answer: str
    grounded: bool
    model_name: str
    citations: list[Evidence]


@router.post("/ask", response_model=AskResponse)
async def ask_knowledge_base(
    body: AskRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> AskResponse:
    """授权检索 + Chat 模型生成带引用来源的答复（无证据直接拒答）。"""
    await authz.require_kbs(ctx, body.kb_ids, GrantLevel.READ)
    container = request.app.state.container
    default_top_k, min_score = container.get_retrieval_settings(ctx.workspace_id)
    effective_top_k = body.top_k or default_top_k

    evidence = await container.authorized_search(
        ctx, body.kb_ids, body.query, top_k=effective_top_k, min_score=min_score
    )
    if not evidence:
        return AskResponse(
            query=body.query,
            answer="当前授权知识库中未找到与问题相关的有效依据，无法回答。",
            grounded=False,
            model_name="refusal",
            citations=[],
        )

    context_blocks = [
        f"[{item.rank}] 标题：{item.title}\n内容：{item.text}" for item in evidence
    ]
    user_prompt = (
        f"用户问题：{body.query}\n\n"
        f"授权参考证据：\n" + "\n\n".join(context_blocks)
    )
    answer, model_name = await container.chat_provider.generate_answer(
        ctx, system_prompt=_SYSTEM_PROMPT, user_prompt=user_prompt
    )
    return AskResponse(
        query=body.query,
        answer=answer,
        grounded=True,
        model_name=model_name,
        citations=evidence,
    )
