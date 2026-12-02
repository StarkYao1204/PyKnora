"""游标分页编解码与参数规范化。"""

from __future__ import annotations

from pyknora.shared.web.pagination import (
    MAX_LIMIT,
    decode_cursor,
    encode_cursor,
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
