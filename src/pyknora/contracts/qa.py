"""C 域的索引和 Embedding 数据契约。"""

from typing import Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)

from pyknora.contracts.knowledge import SourceLocator, SourceRef


class SearchEntry(BaseModel):
    """单个切片在指定 Embedding 配置下的双索引数据。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ref: SourceRef
    embedding_config_id: UUID
    dimension: StrictInt = Field(gt=0)
    embedding: list[StrictFloat]
    keyword_tokens: list[str]

    @model_validator(mode="after")
    def check_dimension(self) -> Self:
        if len(self.embedding) != self.dimension:
            raise ValueError("向量维度与索引条目声明不一致")
        return self


class EmbeddingBatch(BaseModel):
    """按输入顺序排列的向量和本次使用的配置。"""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    model_config_id: UUID
    dimension: StrictInt = Field(gt=0)
    vectors: list[list[StrictFloat]]

    @model_validator(mode="after")
    def check_vectors(self) -> Self:
        if any(len(vector) != self.dimension for vector in self.vectors):
            raise ValueError("Embedding 批次的向量维度不一致")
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
