"""argon2 口令哈希与校验。"""

from __future__ import annotations

from pyknora.shared.security.passwords import hash_password, verify_password


def test_hash_and_verify_roundtrip() -> None:
    hashed = hash_password("correct-horse-battery")
    assert hashed != "correct-horse-battery"
    assert verify_password("correct-horse-battery", hashed) is True


def test_wrong_password_returns_false() -> None:
    hashed = hash_password("right")
    assert verify_password("wrong", hashed) is False


def test_malformed_hash_returns_false() -> None:
    assert verify_password("anything", "not-a-valid-hash") is False
