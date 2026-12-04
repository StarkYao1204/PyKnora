"""G2 校验快照：以当前生效代次的索引为期望来源，构造双路检索样本。

候选代次必须与生效代次覆盖同一批生效版本/切片，并且同一条样本能同时被
向量路与关键词路召回。样本取自生效代次已落库的向量与分词，避免校验依赖
外部模型服务；权限仍由 ContentReader 的二次鉴权逐条复核。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from pyknora.contracts.enums import GenerationStatus
from pyknora.contracts.knowledge import ActiveScope, SourceRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.contracts.retrieval import ConfigFingerprint, GenerationRef
from pyknora.modules.retrieval.fusion import SourceKey
from pyknora.modules.retrieval.generation_validation import (
    ValidationSample,
    ValidationSnapshot,
)
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.modules.retrieval.repository import generation_entries

_MAX_SAMPLES = 3


def _as_list(value: Any) -> list:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return list(value) if isinstance(value, (list, tuple)) else []


async def snapshot_from_active(
    connection: AsyncConnection,
    ref: GenerationRef,
    fingerprint: ConfigFingerprint,
    active: ActiveScope,
    tx: object,
    *,
    read_text: Callable[[SourceRef], Awaitable[str]] | None = None,
    embed_for_config: Callable[[UUID, Sequence[str]], Awaitable[EmbeddingBatch]] | None = None,
    tokenize: Callable[[str], list[str]] | None = None,
) -> ValidationSnapshot:
    """按当前 ACTIVE 代次建立期望来源与检索样本；空库返回空快照。

    换 Embedding 配置时，``read_text`` + ``embed_for_config`` 会把样本正文用
    **目标配置**重新嵌入（旧向量属于旧配置空间，不能用作候选代次的样本）；
    同时用注入的 ``tokenize`` 从正文现算关键词（数据库里的 tsvector 不能直接还原
    成词元列表）。外部调用失败时退回旧向量——校验会因此不通过，而不是让接口 500。
    """
    del tx
    active_id = (
        await connection.execute(
            select(IndexGeneration.id).where(
                IndexGeneration.workspace_id == ref.workspace_id,
                IndexGeneration.kb_id == ref.kb_id,
                IndexGeneration.status == GenerationStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()
    if active_id is None or not active.active_version_ids:
        return ValidationSnapshot(expected_sources=frozenset(), samples=())

    rows = await generation_entries(connection, active_id, active.active_version_ids)
    expected: set[SourceRef] = set()
    samples: list[ValidationSample] = []
    for row in rows:
        source = SourceRef(**{field: row[field] for field in SourceKey._fields})
        expected.add(source)
        if len(samples) >= _MAX_SAMPLES:
            continue
        text: str | None = None
        if read_text is not None and (embed_for_config is not None or tokenize is not None):
            try:
                text = await read_text(source)
            except Exception:  # noqa: BLE001 - 取不到正文时退回旧向量
                text = None
        if tokenize is not None and text:
            tokens = tuple(tokenize(text))
        else:
            tokens = tuple(str(token) for token in _as_list(row["keyword_terms"]))
        if not tokens:
            continue
        batch: EmbeddingBatch | None = None
        if embed_for_config is not None and text:
            try:
                batch = await embed_for_config(fingerprint.embedding_config_id, (text,))
            except Exception:  # noqa: BLE001 - 外部模型失败退化为「校验不通过」
                batch = None
        if (
            batch is not None
            and batch.model_config_id == fingerprint.embedding_config_id
            and len(batch.vectors) == 1
            and any(batch.vectors[0])
        ):
            vector = batch.vectors[0]
            dimension = batch.dimension
        else:
            vector = [float(value) for value in _as_list(row["embedding"])]
            dimension = len(vector)
        if not vector:
            continue
        samples.append(
            ValidationSample(
                batch=EmbeddingBatch(
                    model_config_id=fingerprint.embedding_config_id,
                    dimension=dimension,
                    vectors=[vector],
                ),
                keyword_tokens=tokens,
                expected_hits=frozenset({source}),
            )
        )
    return ValidationSnapshot(expected_sources=frozenset(expected), samples=tuple(samples))
