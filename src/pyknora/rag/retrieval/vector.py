"""pgvector 精确余弦召回。"""

from sqlalchemy import Float, String, bindparam, cast, literal, select
from sqlalchemy.sql import Select
from sqlalchemy.types import UserDefinedType

from pyknora.rag.retrieval.fusion import SourceKey


class _Vector(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **kw):
        return "vector"


def vector_candidates(scoped: Select, limit: int) -> Select:
    # pgvector 必须在混合维度条目完成过滤后再计算距离。
    source = scoped.cte("vector_scope").prefix_with(
        "MATERIALIZED", dialect="postgresql"
    )
    vector = cast(bindparam("query_vector", type_=String), _Vector())
    distance = source.c.embedding.op("<=>", return_type=Float)(vector)
    return (
        select(
            *(source.c[field] for field in SourceKey._fields),
            literal("vector").label("route"),
            (1.0 - distance).label("score"),
        )
        .where(distance < float("inf"))
        .order_by(distance, source.c.version_id, source.c.chunk_id)
        .limit(limit)
    )
