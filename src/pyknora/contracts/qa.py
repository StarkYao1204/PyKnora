"""问答会话与流式事件的契约：会话列表、历史消息、阶段事件与拒答原因。

只放数据形状，不放实现；持久化模型在 qa 模块内。
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pyknora.contracts.common import Time
from pyknora.contracts.enums import AnswerKind, QAStage, RefusalCode


class ConversationView(BaseModel):
    """会话列表项；管理员也只列自己的会话，不跨用户读聊天记录。"""

    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    title: str
    kb_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: Time
    updated_at: Time
    message_count: int = 0


class ConversationPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ConversationView] = Field(default_factory=list)
    next_cursor: str | None = None


class ConversationRenameInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=100)


class MessageView(BaseModel):
    """历史消息视图；引用只含定位与哈希，不含正文。"""

    model_config = ConfigDict(extra="forbid")

    message_id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    status: str
    answer_kind: AnswerKind = AnswerKind.ANSWER
    refusal_code: RefusalCode | None = None
    created_at: Time


class MessagePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MessageView] = Field(default_factory=list)
    next_cursor: str | None = None
    has_more: bool = False


class StageEvent(BaseModel):
    """SSE stage 事件：检索/生成/校验阶段进度。"""

    model_config = ConfigDict(extra="forbid")

    stage: QAStage
    message: str | None = None
    at: Time
