"""幂等指纹确定性。"""

from __future__ import annotations

import uuid

from pyknora.shared.web.idempotency import build_fingerprint, payload_fingerprint


def test_fingerprint_is_deterministic() -> None:
    ws = uuid.uuid4()
    user = uuid.uuid4()
    assert build_fingerprint(ws, user, "/uploads", b"payload") == build_fingerprint(
        ws, user, "/uploads", b"payload"
    )


def test_fingerprint_varies_by_input() -> None:
    ws = uuid.uuid4()
    user = uuid.uuid4()
    base = build_fingerprint(ws, user, "/uploads", b"payload")
    assert build_fingerprint(uuid.uuid4(), user, "/uploads", b"payload") != base
    assert build_fingerprint(ws, user, "/uploads", b"other") != base


def test_payload_fingerprint_is_sha256() -> None:
    assert len(payload_fingerprint(b"x")) == 64
