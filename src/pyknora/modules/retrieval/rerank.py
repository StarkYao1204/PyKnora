"""Reranker 精排与降级：外部重排不可用时保留 RRF 顺序，检索不中断。

设计约束：
- 降级是对外的静默行为，任何失败都不向调用方抛异常。
- ``asyncio.CancelledError`` 属于 ``BaseException``，不会被 ``except Exception``
  捕获，因此用户取消仍能正常中断检索。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Literal
from uuid import UUID

logger = logging.getLogger(__name__)

RerankMode = Literal["RERANK", "RRF_ONLY"]

DegradeReason = Literal[
    "NOT_CONFIGURED",
    "TIMEOUT",
    "ERROR",
    "INVALID_RESPONSE",
    "NO_CANDIDATES",
]

# 返回 None 表示「该工作区未配置 Rerank」，抛异常表示「调用失败」。
RerankCall = Callable[[UUID, str, Sequence[str]], Awaitable[list[float] | None]]


@dataclass(frozen=True, slots=True)
class RerankOutcome:
    scores: list[float] | None
    mode: RerankMode
    reason: DegradeReason | None = None

    @property
    def degraded(self) -> bool:
        return self.scores is None


async def rerank_with_fallback(
    rerank: RerankCall | None,
    workspace_id: UUID,
    query: str,
    documents: Sequence[str],
    *,
    timeout_s: float,
) -> RerankOutcome:
    """调用精排，任何失败都退化为 ``RRF_ONLY``。"""
    if not documents:
        return RerankOutcome(None, "RRF_ONLY", "NO_CANDIDATES")
    if rerank is None:
        return RerankOutcome(None, "RRF_ONLY", "NOT_CONFIGURED")
    if timeout_s <= 0:
        return RerankOutcome(None, "RRF_ONLY", "TIMEOUT")

    try:
        scores = await asyncio.wait_for(
            rerank(workspace_id, query, list(documents)), timeout=timeout_s
        )
    except TimeoutError:
        logger.warning("rerank timeout, fallback to rrf", extra={"timeout_s": timeout_s})
        return RerankOutcome(None, "RRF_ONLY", "TIMEOUT")
    except Exception as exc:  # 降级必须吞掉一切可恢复异常
        logger.warning("rerank failed, fallback to rrf: %s", exc)
        return RerankOutcome(None, "RRF_ONLY", "ERROR")

    if scores is None:
        return RerankOutcome(None, "RRF_ONLY", "NOT_CONFIGURED")
    if len(scores) != len(documents) or not all(isfinite(score) for score in scores):
        logger.warning(
            "rerank returned unusable scores, fallback to rrf",
            extra={"expected": len(documents), "received": len(scores)},
        )
        return RerankOutcome(None, "RRF_ONLY", "INVALID_RESPONSE")

    return RerankOutcome(list(scores), "RERANK")
