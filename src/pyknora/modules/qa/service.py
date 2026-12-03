"""流式问答编排：事件流是唯一事实来源，终态恰好一次。

先授权检索并推送 citations，再逐段推送模型输出；取消/异常都收敛到终态，
并把最终结果落库。本模块只依赖 contracts 与注入的回调，不 import 其他业务模块。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from pyknora.contracts.retrieval import Evidence
from pyknora.modules.qa.events import CITATIONS, DELTA, DONE, ERROR, META

Persist = Callable[[str, str, list[dict[str, Any]]], Awaitable[None]]
ChatStream = Callable[[str], AsyncIterator[str]]

_REFUSAL = "当前授权知识库中未找到与问题相关的有效依据，无法回答。"


def _history_block(history: list[tuple[str, str]]) -> str:
    if not history:
        return ""
    lines = [f"{role}：{content}" for role, content in history]
    return "此前对话：\n" + "\n".join(lines) + "\n\n"


async def stream_events(
    *,
    run_id: uuid.UUID,
    conversation_id: uuid.UUID,
    query: str,
    evidence: list[Evidence],
    history: list[tuple[str, str]],
    chat_stream: ChatStream,
    cancel: Any,
    persist: Persist,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """产出 (event, data) 序列；调用方负责编码为 SSE 帧。"""
    yield META, {"run_id": str(run_id), "conversation_id": str(conversation_id)}
    payloads = [item.model_dump(mode="json") for item in evidence]
    yield CITATIONS, {"items": payloads}

    if not evidence:
        await persist("ABSTAINED", _REFUSAL, [])
        yield DELTA, {"text": _REFUSAL}
        yield (
            DONE,
            {
                "run_id": str(run_id),
                "status": "abstained",
                "answer": _REFUSAL,
                "usage": {"evidence": 0, "citation_count": 0, "output_chars": len(_REFUSAL)},
            },
        )
        return

    blocks = [f"[{item.rank}] 标题：{item.title}\n内容：{item.text}" for item in evidence]
    user_prompt = (
        _history_block(history) + f"用户问题：{query}\n\n授权参考证据：\n" + "\n\n".join(blocks)
    )
    pieces: list[str] = []
    try:
        async for piece in chat_stream(user_prompt):
            if cancel.is_cancelled():
                break
            pieces.append(piece)
            yield DELTA, {"text": piece}
    except Exception as exc:  # 模型/网络故障：终态 error，不再输出 delta
        answer = "".join(pieces)
        await persist("FAILED", answer, payloads)
        yield (
            ERROR,
            {
                "run_id": str(run_id),
                "error": {"code": "DEPENDENCY_UNAVAILABLE", "message": str(exc) or str(type(exc))},
            },
        )
        return

    answer = "".join(pieces)
    usage = {
        "evidence": len(evidence),
        "citation_count": len(evidence),
        "output_chars": len(answer),
    }
    if cancel.is_cancelled():
        await persist("CANCELLED", answer, payloads)
        yield (
            DONE,
            {
                "run_id": str(run_id),
                "status": "cancelled",
                "answer": answer,
                "usage": usage,
            },
        )
        return

    await persist("COMPLETED", answer, payloads)
    yield (
        DONE,
        {
            "run_id": str(run_id),
            "status": "completed",
            "answer": answer,
            "usage": usage,
        },
    )
