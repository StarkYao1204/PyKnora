"""使用分词结果与 PostgreSQL 全文索引召回。"""

from sqlalchemy import Float, String, bindparam, func, literal, literal_column
from sqlalchemy.sql import Select

from pyknora.modules.retrieval.fusion import SourceKey


def tokenize_keywords(text: str) -> list[str]:
    """供文档和问题共用的关键词分词。"""
    import jieba

    return [token for token in jieba.cut(text) if any(char.isalnum() for char in token)]


def keyword_candidates(scoped: Select, limit: int) -> Select:
    fields = scoped.selected_columns
    query = func.plainto_tsquery(
        literal_column("'simple'"), bindparam("keyword_query", type_=String)
    )
    score = func.ts_rank(fields.keyword_terms, query, type_=Float)
    return (
        scoped.with_only_columns(
            *(fields[field] for field in SourceKey._fields),
            literal("keyword").label("route"),
            score.label("score"),
            maintain_column_froms=True,
        )
        .where(fields.keyword_terms.bool_op("@@")(query))
        .order_by(score.desc(), fields.version_id, fields.chunk_id)
        .limit(limit)
    )
