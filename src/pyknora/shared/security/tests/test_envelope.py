"""信封加密：AES-GCM 加解密与版本校验。"""

from __future__ import annotations

import pytest

from pyknora.shared.security.envelope import (
    decrypt_secret,
    derive_master_key,
    encrypt_secret,
)


def test_roundtrip() -> None:
    key = derive_master_key("test-master-key")
    envelope = encrypt_secret("sk-secret-123", key, 1)
    assert "sk-secret-123" not in envelope
    assert decrypt_secret(envelope, key, 1) == "sk-secret-123"


def test_same_plaintext_produces_different_ciphertext() -> None:
    key = derive_master_key("test-master-key")
    assert encrypt_secret("same", key, 1) != encrypt_secret("same", key, 1)


def test_version_mismatch_rejected() -> None:
    key = derive_master_key("test-master-key")
    envelope = encrypt_secret("secret", key, 1)
    with pytest.raises(ValueError):
        decrypt_secret(envelope, key, 2)


def test_wrong_master_key_rejected() -> None:
    key = derive_master_key("test-master-key")
    other = derive_master_key("another-key")
    envelope = encrypt_secret("secret", key, 1)
    with pytest.raises(ValueError):
        decrypt_secret(envelope, other, 1)


def test_missing_master_key_rejected() -> None:
    with pytest.raises(ValueError):
        derive_master_key("")


def test_malformed_envelope_rejected() -> None:
    key = derive_master_key("test-master-key")
    with pytest.raises(ValueError):
        decrypt_secret("not-an-envelope", key, 1)
