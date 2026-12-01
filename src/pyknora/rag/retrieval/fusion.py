"""合并向量与关键词候选，以排名融合不同分数尺度。"""

from dataclasses import dataclass
from math import isfinite
from typing import Literal, NamedTuple
from uuid import UUID


class SourceKey(NamedTuple):
    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_id: UUID


@dataclass(frozen=True, slots=True)
class IndexHit:
    source: SourceKey
    route: Literal["vector", "keyword"]
    score: float


def fuse_hits(hits: list[IndexHit]) -> list[tuple[SourceKey, float]]:
    scores: dict[SourceKey, float] = {}
    for route in ("vector", "keyword"):
        ranked = sorted(
            (hit for hit in hits if hit.route == route and isfinite(hit.score)),
            key=lambda hit: (-hit.score, hit.source),
        )
        seen: set[SourceKey] = set()
        for hit in ranked:
            if hit.source in seen:
                continue
            seen.add(hit.source)
            scores[hit.source] = scores.get(hit.source, 0.0) + 1.0 / (60 + len(seen))

    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
