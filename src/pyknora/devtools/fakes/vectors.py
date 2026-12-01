"""Deterministic L2-normalized embedding vector generator (single source of truth)."""

from __future__ import annotations

import hashlib
import math
import struct
from uuid import UUID


def deterministic_vector(
    model_config_id: UUID, dimension: int, text: str
) -> list[float]:
    """Derive a deterministic L2-normalized float vector from (config_id, dim, text)."""
    if dimension <= 0:
        raise ValueError("dimension must be positive.")

    raw_values: list[float] = []
    block_idx = 0
    while len(raw_values) < dimension:
        payload = f"{model_config_id}:{dimension}:{block_idx}:{text}".encode()
        digest = hashlib.sha256(payload).digest()
        for offset in range(0, len(digest), 4):
            if len(raw_values) >= dimension:
                break
            (uint_val,) = struct.unpack(">I", digest[offset : offset + 4])
            # Map uint32 deterministically into [-1.0, 1.0].
            raw_values.append((uint_val / 2147483647.5) - 1.0)
        block_idx += 1

    norm = math.sqrt(sum(v * v for v in raw_values))
    if norm == 0.0:
        return [1.0 if i == 0 else 0.0 for i in range(dimension)]
    return [round(v / norm, 6) for v in raw_values]


def vector_sample_sha256(vectors: list[list[float]]) -> str:
    """Compute a stable SHA-256 digest over sampled quantized vectors."""
    hasher = hashlib.sha256()
    for vec in vectors:
        formatted = ",".join(f"{v:.6f}" for v in vec)
        hasher.update(formatted.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-dimension vectors."""
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)
