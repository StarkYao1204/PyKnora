"""合并向量与关键词候选，以排名融合不同分数尺度。"""

from dataclasses import dataclass
from math import isfinite
from typing import Literal, NamedTuple
from uuid import UUID

DEFAULT_RRF_K = 60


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


def fuse_hits(
    hits: list[IndexHit],
    *,
    k: int = DEFAULT_RRF_K,
    vector_weight: float = 1.0,
    keyword_weight: float = 1.0,
) -> list[tuple[SourceKey, float]]:
    """按加权 Reciprocal Rank Fusion 合并两路排名。

    两路的分数不可比（余弦相似度 vs ts_rank），因此只看名次：同一片段在
    每条路由内的名次贡献 ``route_weight / (k+rank)``，跨路由累加。同一路由内的
    重复命中去重，只计最靠前的一次；该路由内没有任何命中的片段不计分。
    """
    if k < 1:
        raise ValueError("RRF 平滑常数必须为正")
    if vector_weight < 0 or keyword_weight < 0:
        raise ValueError("路由权重不能为负")
    if vector_weight == 0 and keyword_weight == 0:
        raise ValueError("向量权重与关键词权重不能同时为 0")
    weights = {"vector": vector_weight, "keyword": keyword_weight}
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
            scores[hit.source] = scores.get(hit.source, 0.0) + weights[route] / (k + len(seen))

    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
