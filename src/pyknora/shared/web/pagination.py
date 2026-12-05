"""游标分页编解码。

01 §1：分页统一 limit 默认 20、最大 100；cursor 为与租户及筛选条件绑定的
不透明值。这里提供游标的 base64url 编解码、keyset 游标（时间 + 主键）的统一解码，
以及参数规范化；「与租户/筛选绑定」由调用方在查询条件本身保证（查询必带 workspace_id
与相同筛选）。
"""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass
from datetime import datetime

from pyknora.contracts.errors import DomainError, ErrorCode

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
    """解码游标；非法输入抛 ValueError。"""
    padding = "=" * (-len(cursor) % 4)
    return base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")


def encode_keyset(created_at: datetime, key: uuid.UUID) -> str:
    """keyset 游标：排序时间 + 主键，编码为不透明值。"""
    return encode_cursor(f"{created_at.isoformat()}|{key}")


def decode_keyset(cursor: str) -> tuple[datetime, uuid.UUID]:
    """解码 keyset 游标；非法游标抛 400 INVALID_CURSOR。

    游标来自客户端，可能被截断或篡改：必须是「ISO 时间|UUID」，否则按参数不合法返回 400，
    而不是让 ValueError 一路冒成 500。
    """
    try:
        dt_part, _, key_part = decode_cursor(cursor).partition("|")
        return datetime.fromisoformat(dt_part), uuid.UUID(key_part)
    except (ValueError, TypeError) as exc:
        raise DomainError(ErrorCode.INVALID_CURSOR, "分页游标不合法，请从第一页重新加载。") from exc


def page_request(limit: int | None, cursor: str | None) -> PageRequest:
    """规范化分页参数：limit 夹在 [1, 100]，缺省 20；游标透传。"""
    resolved = DEFAULT_LIMIT if limit is None else max(1, min(limit, MAX_LIMIT))
    return PageRequest(limit=resolved, cursor=cursor)
