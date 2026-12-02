"""M5 混合检索与来源定位的契约：索引条目、检索证据，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Sequence
from typing import Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.models import EmbeddingMigrationPlan


class SearchEntry(BaseModel):
    """单个切片在指定 Embedding 配置下的双索引数据。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ref: SourceRef
    embedding_config_id: uuid.UUID
    dimension: StrictInt = Field(gt=0)
    embedding: list[StrictFloat]
    keyword_tokens: list[str]

    @model_validator(mode="after")
    def check_dimension(self) -> Self:
        if len(self.embedding) != self.dimension:
            raise ValueError("向量维度与索引条目声明不一致")
        return self


class Evidence(BaseModel):
    """检索返回的切片原文、定位与融合分数。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ref: SourceRef
    text: str
    locator: SourceLocator
    title: str
    score: StrictFloat
    rank: StrictInt = Field(ge=1)


@runtime_checkable
class IndexWritePort(Protocol):
    def upsert_pending(
        self,
        attempt: object,
        entries: Sequence[object],
        tx: object,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> Awaitable[int]: ...

    def delete_version(self, ref: object, tx: object) -> Awaitable[int]: ...


@runtime_checkable
class RetrievalPort(Protocol):
    def hybrid_search(
        self, scope: object, query: str, budget: object
    ) -> Awaitable[list[object]]: ...
