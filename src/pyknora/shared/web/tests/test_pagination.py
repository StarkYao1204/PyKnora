"""游标分页编解码与参数规范化。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from pyknora.contracts.errors import DomainError
from pyknora.shared.web.pagination import (
    MAX_LIMIT,
    decode_cursor,
    decode_keyset,
    encode_cursor,
    encode_keyset,
    page_request,
)


def test_cursor_roundtrip() -> None:
    raw = "10000000-0000-4000-8000-000000000001"
    assert decode_cursor(encode_cursor(raw)) == raw


def test_page_request_default_limit() -> None:
    req = page_request(None, None)
    assert req.limit == 20
    assert req.cursor is None


def test_page_request_clamps_limit() -> None:
    assert page_request(0, None).limit == 1
    assert page_request(999, None).limit == MAX_LIMIT


def test_page_request_passes_cursor() -> None:
    req = page_request(50, "abc")
    assert req.limit == 50
    assert req.cursor == "abc"


def test_keyset_cursor_roundtrip() -> None:
    created_at, key = datetime(2026, 12, 5, tzinfo=UTC), uuid.uuid4()
    assert decode_keyset(encode_keyset(created_at, key)) == (created_at, key)


@pytest.mark.parametrize(
    "cursor",
    [
        "!not-a-cursor!",
        "",  # 被截断的游标
        "MjAyNi0xMi0wNVQwMDowMDowMCswMDowMA",  # 只有时间、没有主键
        "MjAyNi0xMi0wNVQwMDowMDowMCswMDowMHxub3QtYS11dWlk",  # 主键不是 UUID
    ],
)
def test_invalid_keyset_cursor_is_a_domain_error(cursor) -> None:
    """游标来自客户端：非法值要变成 400 INVALID_CURSOR，而不是让 ValueError 冒成 500。"""
    with pytest.raises(DomainError) as raised:
        decode_keyset(cursor)
    assert raised.value.code == "INVALID_CURSOR"
    assert raised.value.status == 400
