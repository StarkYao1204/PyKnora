"""CSRF 令牌生成与常量时间比较。"""

from __future__ import annotations

from pyknora.shared.security.csrf import csrf_tokens_equal, generate_csrf_token


def test_generate_token_is_random() -> None:
    assert generate_csrf_token() != generate_csrf_token()


def test_equal_tokens_compare_true() -> None:
    token = generate_csrf_token()
    assert csrf_tokens_equal(token, token) is True


def test_different_tokens_compare_false() -> None:
    assert csrf_tokens_equal(generate_csrf_token(), generate_csrf_token()) is False
