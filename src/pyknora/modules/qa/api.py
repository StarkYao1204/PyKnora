"""授权知识问答 HTTP 路由（检索 → 证据校验 → Chat 模型生成答复）。

由 ``app/routers.py`` 自动发现并挂载在 ``/api/v1`` 下。
同步 /ask 与 SSE /ask/stream 共用同一条授权检索管线；SSE 事件顺序遵循手册：
meta → citations → delta* → done/error。Chat 模型由 ``ChatProvider`` 通过
LangChain ``init_chat_model`` 统一初始化，支持 ``astream`` 逐段输出。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from pyknora.contracts.enums import GrantLevel
from pyknora.contracts.identity import AuthContext, AuthzPort
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.qa import repository
from pyknora.modules.qa.cancellation import registry
from pyknora.modules.qa.events import encode_sse
from pyknora.modules.qa.service import stream_events
from pyknora.modules.qa.workspace_settings import read_workspace_settings
from pyknora.shared.web.dependencies import current_context, get_authz, require_csrf
from pyknora.shared.web.errors import invalid_request, not_found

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
    settings = request.app.state.settings
    default_top_k, min_score = await read_workspace_settings(
        container.session_factory,
        ctx.workspace_id,
        default_top_k=settings.retrieval_top_k,
        default_min_score=settings.retrieval_min_score,
    )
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

    context_blocks = [f"[{item.rank}] 标题：{item.title}\n内容：{item.text}" for item in evidence]
    user_prompt = f"用户问题：{body.query}\n\n授权参考证据：\n" + "\n\n".join(context_blocks)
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


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    kb_ids: list[uuid.UUID]
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: uuid.UUID
    role: str
    content: str
    citations: list[dict]
    status: str
    created_at: datetime


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kb_ids: list[uuid.UUID] = Field(min_length=1)


class StreamAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[uuid.UUID] | None = Field(default=None, min_length=1)
    conversation_id: uuid.UUID | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)


@router.post(
    "/conversations",
    response_model=ConversationOut,
    dependencies=[Depends(require_csrf)],
)
async def create_conversation(
    body: ConversationCreateRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> ConversationOut:
    """创建绑定知识库集合的会话；kb_ids 仅为用户意图，服务端逐库复核。"""
    kb_ids = body.kb_ids
    await authz.require_kbs(ctx, kb_ids, GrantLevel.READ)
    container = request.app.state.container
    async with container.session_factory() as db:
        conversation = await repository.create_conversation(
            db, workspace_id=ctx.workspace_id, actor_id=ctx.actor_id, kb_ids=kb_ids
        )
        await db.commit()
    return ConversationOut(
        conversation_id=conversation.conversation_id,
        kb_ids=kb_ids,
        created_at=conversation.created_at,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def list_conversation_messages(
    conversation_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> list[MessageOut]:
    """读取本人会话的消息记录（跨租户或他人会话统一 404）。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        conversation = await repository.get_conversation(
            db,
            workspace_id=ctx.workspace_id,
            actor_id=ctx.actor_id,
            conversation_id=conversation_id,
        )
        if conversation is None:
            raise not_found("会话不存在。")
        messages = await repository.list_messages(
            db, workspace_id=ctx.workspace_id, conversation_id=conversation_id
        )
    return [
        MessageOut(
            message_id=item.message_id,
            role=item.role,
            content=item.content,
            citations=item.citations,
            status=item.status,
            created_at=item.created_at,
        )
        for item in messages
    ]


@router.post("/ask/stream", dependencies=[Depends(require_csrf)])
async def ask_stream(
    body: StreamAskRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
    authz: Annotated[AuthzPort, Depends(get_authz)],
) -> StreamingResponse:
    """SSE 流式问答：先授权检索，再逐段输出，终态恰好一次。"""
    container = request.app.state.container
    settings = request.app.state.settings

    async with container.session_factory() as db:
        if body.conversation_id is None:
            if not body.kb_ids:
                raise invalid_request("新建会话问答必须指定 kb_ids。")
            conversation = await repository.create_conversation(
                db, workspace_id=ctx.workspace_id, actor_id=ctx.actor_id, kb_ids=body.kb_ids
            )
        else:
            conversation = await repository.get_conversation(
                db,
                workspace_id=ctx.workspace_id,
                actor_id=ctx.actor_id,
                conversation_id=body.conversation_id,
            )
            if conversation is None:
                raise not_found("会话不存在。")
        await db.commit()
        conversation_id = conversation.conversation_id
        kb_ids = body.kb_ids if body.kb_ids else [uuid.UUID(item) for item in conversation.kb_ids]

    await authz.require_kbs(ctx, kb_ids, GrantLevel.READ)
    default_top_k, min_score = await read_workspace_settings(
        container.session_factory,
        ctx.workspace_id,
        default_top_k=settings.retrieval_top_k,
        default_min_score=settings.retrieval_min_score,
    )
    evidence = await container.authorized_search(
        ctx,
        kb_ids,
        body.query,
        top_k=body.top_k or default_top_k,
        min_score=min_score,
    )

    async with container.session_factory() as db:
        previous = await repository.list_messages(
            db, workspace_id=ctx.workspace_id, conversation_id=conversation_id, limit=6
        )
        history = [("用户" if m.role == "USER" else "助手", m.content) for m in previous]
        await repository.add_message(
            db,
            workspace_id=ctx.workspace_id,
            conversation_id=conversation_id,
            role="USER",
            content=body.query,
        )
        run_id = uuid.uuid4()
        await repository.add_message(
            db,
            workspace_id=ctx.workspace_id,
            conversation_id=conversation_id,
            role="ASSISTANT",
            content="",
            run_id=run_id,
            status="RUNNING",
        )
        await db.commit()

    cancel = registry.create(run_id)

    async def persist(status: str, content: str, citations: list[dict]) -> None:
        async with container.session_factory() as db:
            await repository.finish_run(
                db,
                workspace_id=ctx.workspace_id,
                run_id=run_id,
                status=status,
                content=content,
                citations=citations,
            )
            await db.commit()

    async def chat_stream(prompt: str):
        async for piece in container.chat_provider.astream_answer(
            ctx, system_prompt=_SYSTEM_PROMPT, user_prompt=prompt, cancel=cancel
        ):
            yield piece

    async def sse_generator():
        sequence = 0
        try:
            async for event, data in stream_events(
                run_id=run_id,
                conversation_id=conversation_id,
                query=body.query,
                evidence=evidence,
                history=history,
                chat_stream=chat_stream,
                cancel=cancel,
                persist=persist,
            ):
                sequence += 1
                yield encode_sse(event, data, sequence)
        finally:
            registry.discard(run_id)

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class CancelOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    cancelled: bool


@router.post(
    "/runs/{run_id}/cancel",
    response_model=CancelOut,
    dependencies=[Depends(require_csrf)],
)
async def cancel_run(
    run_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> CancelOut:
    """先落库取消意图，再置位进程内信号；他人 run 统一 404。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        message = await repository.message_by_run(
            db, workspace_id=ctx.workspace_id, actor_id=ctx.actor_id, run_id=run_id
        )
        if message is None:
            raise not_found("运行不存在。")
        accepted = await repository.request_cancel(db, workspace_id=ctx.workspace_id, run_id=run_id)
        await db.commit()
    if accepted:
        registry.cancel(run_id)
    return CancelOut(run_id=run_id, cancelled=accepted)


class RunOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    status: str
    cancel_requested: bool
    answer: str


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(
    run_id: uuid.UUID,
    request: Request,
    ctx: Annotated[AuthContext, Depends(current_context)],
) -> RunOut:
    """查询流式运行的最终状态（断线后仍可追溯）。"""
    container = request.app.state.container
    async with container.session_factory() as db:
        message = await repository.message_by_run(
            db, workspace_id=ctx.workspace_id, actor_id=ctx.actor_id, run_id=run_id
        )
        if message is None:
            raise not_found("运行不存在。")
    return RunOut(
        run_id=run_id,
        status=message.status,
        cancel_requested=message.cancel_requested,
        answer=message.content,
    )
