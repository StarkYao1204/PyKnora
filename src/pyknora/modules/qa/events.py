"""SSE 事件格式：meta → delta… → citations → done / error（事件流唯一事实来源）。"""

from __future__ import annotations

import json
from typing import Any

META = "meta"
STAGE = "stage"
CITATIONS = "citations"
DELTA = "delta"
DONE = "done"
ERROR = "error"

TERMINAL_EVENTS = frozenset({DONE, ERROR})

# 依赖（检索、模型）故障时下发给用户的固定文案。
# 异常原文可能带上游报错体、数据库主机名甚至密钥片段，只进服务端日志与结构化排查，
# 不进 SSE、不进对话、不进运行记录里用户可见的失败原因。
ERROR_MESSAGE = "依赖服务暂时不可用，请稍后重试。"


def encode_sse(event: str, data: dict[str, Any], sequence: int) -> str:
    """单帧文本；调用方保证终态事件恰好一次，且之后不再发 delta。"""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
    return f"id: {sequence}\nevent: {event}\ndata: {payload}\n\n"
