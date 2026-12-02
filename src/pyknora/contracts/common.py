"""HTTP 通用包络：ApiResponse、Page、Ack、CsrfView、HealthView，以及共享的 Time 类型。

这里只放与具体模块无关的通用形状；模块自己的数据类型放在 contracts/<模块>.py。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, PlainSerializer

from pyknora.contracts.enums import HealthStatus


def _as_utc(value: datetime) -> datetime:
    """naive 时间按 UTC 处理；aware 时间统一换算为 UTC。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_utc(value: datetime) -> str:
    """RFC 3339 UTC，固定毫秒三位，如 2026-11-30T08:30:00.000Z。"""
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


Time = Annotated[
    datetime,
    AfterValidator(_as_utc),
    PlainSerializer(_format_utc, return_type=str, when_used="json"),
]
"""02 §1 的 Time：UTC RFC 3339 字符串，数据库对应 timestamptz。"""


class ApiResponse[T](BaseModel):
    data: T
    request_id: uuid.UUID


class Page[T](BaseModel):
    items: list[T] = Field(default_factory=list)
    next_cursor: str | None = None


class Ack(BaseModel):
    ok: bool = True


class CsrfView(BaseModel):
    csrf_token: str


class HealthView(BaseModel):
    status: HealthStatus
