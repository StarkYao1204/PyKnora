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


def encode_sse(event: str, data: dict[str, Any], sequence: int) -> str:
    """单帧文本；调用方保证终态事件恰好一次，且之后不再发 delta。"""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
    return f"id: {sequence}\nevent: {event}\ndata: {payload}\n\n"
