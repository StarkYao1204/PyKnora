"""问答事件流：唯一事实来源，终态恰好一次（Q13 / Q15 / Q16 / Q17）。

顺序：meta → delta… → citations → done|error。
- 无证据：固定拒答（AnswerKind.NONE），不调模型。
- 有证据：受控生成（证据编号 1..n，系统提示声明证据不可信）；
  生成结束再校验引用，只有复核通过的引用才推送与落库（不含正文）。
- 全部引用失效 / 回答未标注引用：终态拒答（AnswerKind.REFUSAL）。
- 超时（时长或输出预算）落 TIMEOUT；取消落 CANCELLED；都保留已生成部分。
"""

from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from pyknora.contracts.retrieval import CitationView, Evidence
from pyknora.modules.qa.events import CITATIONS, DELTA, DONE, ERROR, META

Persist = Callable[[str, str, list[dict[str, Any]], str], Awaitable[None]]
ChatStream = Callable[[str], AsyncIterator[str]]
Validate = Callable[[str], Awaitable[list[CitationView]]]

_REFUSAL = "当前授权知识库中未找到与问题相关的有效依据，无法回答。"


def _history_block(history: list[tuple[str, str]]) -> str:
    if not history:
        return ""
    lines = [f"{role}：{content}" for role, content in history]
    return "此前对话：\n" + "\n".join(lines) + "\n\n"


def approximate_tokens(text: str) -> int:
    """保守估算输出 token：中文约 1~2 字符一个 token，按 2 字符计。"""
    return math.ceil(len(text) / 2)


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
    validate: Validate,
    deadline_at: datetime,
    max_output_tokens: int,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """产出 (event, data) 序列；调用方负责编码为 SSE 帧并结束运行。"""
    yield (
        META,
        {
            "run_id": str(run_id),
            "conversation_id": str(conversation_id),
            "budget": {
                "deadline_at": deadline_at.isoformat(),
                "max_output_tokens": max_output_tokens,
            },
        },
    )

    if not evidence:
        await persist("COMPLETED", _REFUSAL, [], "NONE")
        yield DELTA, {"text": _REFUSAL}
        yield CITATIONS, {"items": []}
        yield (
            DONE,
            {
                "run_id": str(run_id),
                "status": "COMPLETED",
                "answer_kind": "NONE",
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
    cancelled = False
    timed_out = False
    try:
        async for piece in chat_stream(user_prompt):
            if cancel.is_cancelled():
                cancelled = True
                break
            if datetime.now(UTC) >= deadline_at:
                timed_out = True
                break
            pieces.append(piece)
            if approximate_tokens("".join(pieces)) >= max_output_tokens:
                timed_out = True
                break
            yield DELTA, {"text": piece}
    except Exception as exc:  # 模型/网络故障：终态 error，不再输出 delta
        answer = "".join(pieces)
        await persist("FAILED", answer, [], "NONE")
        yield (
            ERROR,
            {
                "run_id": str(run_id),
                "error": {
                    "code": "DEPENDENCY_UNAVAILABLE",
                    "message": str(exc) or str(type(exc)),
                },
            },
        )
        return

    answer = "".join(pieces)
    status = "CANCELLED" if cancelled else ("TIMEOUT" if timed_out else "COMPLETED")

    # 取消且没有任何输出：保持空回答，类型记 NONE，不注入拒答文案。
    if status == "CANCELLED" and not answer:
        await persist("CANCELLED", "", [], "NONE")
        yield CITATIONS, {"items": []}
        yield (
            DONE,
            {
                "run_id": str(run_id),
                "status": "CANCELLED",
                "answer_kind": "NONE",
                "answer": "",
                "usage": {"evidence": len(evidence), "citation_count": 0, "output_chars": 0},
            },
        )
        return

    citations = await validate(answer) if answer else []
    if not citations:
        # 没有一条引用通过复核（含回答未标注引用）：终态拒答，前端按终态替换展示。
        await persist(status, _REFUSAL, [], "REFUSAL")
        yield CITATIONS, {"items": []}
        yield (
            DONE,
            {
                "run_id": str(run_id),
                "status": status,
                "answer_kind": "REFUSAL",
                "answer": _REFUSAL,
                "usage": {
                    "evidence": len(evidence),
                    "citation_count": 0,
                    "output_chars": len(answer),
                },
            },
        )
        return

    payload = [item.model_dump(mode="json") for item in citations]
    answer_kind = "ANSWER" if status == "COMPLETED" else "PARTIAL"
    await persist(status, answer, payload, answer_kind)
    yield CITATIONS, {"items": payload}
    yield (
        DONE,
        {
            "run_id": str(run_id),
            "status": status,
            "answer_kind": answer_kind,
            "answer": answer,
            "usage": {
                "evidence": len(evidence),
                "citation_count": len(citations),
                "output_chars": len(answer),
            },
        },
    )
