"""游标分页编解码。

01 §1：分页统一 limit 默认 20、最大 100；cursor 为与租户及筛选条件绑定的
不透明值。这里提供游标的 base64url 编解码与参数规范化；「与租户/筛选绑定」
由调用方在查询条件本身保证（查询必带 workspace_id 与相同筛选）。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


@dataclass(frozen=True)
class PageRequest:
    limit: int
    cursor: str | None


def encode_cursor(value: str) -> str:
    """把排序键编码为不透明游标（base64url，去填充）。"""
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> str:
    """解码游标；非法输入抛 ValueError，由上层映射为 INVALID_CURSOR。"""
    padding = "=" * (-len(cursor) % 4)
    return base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")


def page_request(limit: int | None, cursor: str | None) -> PageRequest:
    """规范化分页参数：limit 夹在 [1, 100]，缺省 20；游标透传。"""
    resolved = DEFAULT_LIMIT if limit is None else max(1, min(limit, MAX_LIMIT))
    return PageRequest(limit=resolved, cursor=cursor)
