"""为独立检索装配 C 的 PostgreSQL 查询与源数据端口。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Select

from pyknora.contracts.models import EmbeddingBatch
from pyknora.modules.retrieval.fusion import IndexHit
from pyknora.modules.retrieval.keyword import tokenize_keywords
from pyknora.modules.retrieval.repository import search_index

if TYPE_CHECKING:
    from pyknora.contracts.knowledge import ActiveScope


class PostgresRecall:
    def __init__(
        self,
        connection: AsyncConnection,
        active_versions_for: Callable[[ActiveScope], Awaitable[Select]],
        tokenize: Callable[[str], list[str]] = tokenize_keywords,
        candidate_limit: int = 20,
        *,
        vector_only: bool = False,
    ) -> None:
        if candidate_limit < 1:
            raise ValueError("候选数量上限必须为正")
        self._connection = connection
        self._active_versions_for = active_versions_for
        self._tokenize = tokenize
        self._candidate_limit = candidate_limit
        # vector 模式只走向量一路：关键词词元置空，search_index 不再拼关键词分支。
        self._vector_only = vector_only

    async def __call__(
        self, scope: ActiveScope, query: str, batch: EmbeddingBatch
    ) -> list[IndexHit]:
        active_versions = await self._active_versions_for(scope)
        return await search_index(
            self._connection,
            workspace_id=scope.scope.context.workspace_id,
            kb_ids=scope.scope.kb_ids,
            active_versions=active_versions,
            batch=batch,
            keyword_tokens=[] if self._vector_only else self._tokenize(query),
            limit=self._candidate_limit,
        )
