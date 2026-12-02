"""入库流水线 A 侧编排：解析 → 切片 → 嵌入 → 构造带向量的索引条目。

边界：
- 本模块只产出 ``list[SearchEntry]``，**不写索引**。索引写入已拍板归 B，
  由调用方把条目交给 B 的 ``IndexWritePort`` 落库（交付端口待 A/B 对齐）。
- 分词函数由调用方注入（``tokenize``），A 不 import retrieval 模块的实现：
  索引与查询必须用同一套分词，但那套实现归 C，跨模块直接 import 违反协作红线。

事务：本模块不 commit、不 rollback。事务边界在调用方（B / Worker）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import TextChunk
from pyknora.contracts.knowledge import SourceRef, VersionRef
from pyknora.contracts.models import EmbeddingBatch, ModelProviderPort
from pyknora.contracts.retrieval import SearchEntry

from .chunking import to_source_ref

# 分词器签名：给一段正文，返回关键词 token 列表。由调用方注入 retrieval 侧同一套实现。
Tokenizer = Callable[[str], list[str]]


async def build_entries(
    ctx: AuthContext,
    ref: VersionRef,
    chunks: Sequence[TextChunk],
    model_provider: ModelProviderPort,
    tokenize: Tokenizer,
) -> list[SearchEntry]:
    """把切片批量嵌入并构造为索引条目；不写库、不提交事务。

    Args:
        ctx: 当前调用者的可信身份上下文（可信，来自服务端）。
        ref: 文档版本的四元组归属，用于给每个切片配 SourceRef。
        chunks: 已切片的有序文本块。
        model_provider: 由 container 注入的嵌入端口。
        tokenize: 关键词分词器，由调用方注入且与检索侧保持同一套。

    Returns:
        与 chunks 一一对应的 SearchEntry，顺序一致。

    Raises:
        ValueError: 嵌入返回的向量数量与切片数量不一致。
    """
    if not chunks:
        return []

    texts = [chunk.text for chunk in chunks]
    # ★ 契约 contracts/models.py:148 声明首参是 AuthContext，这里按契约传 ctx；
    #   真实实现 EmbeddingProvider 与 Fake 会读 ctx.auth.workspace_id（ExecutionContext），
    #   该处契约与实现不一致，联调时若报 AttributeError 需由 models 线统一签名。
    batch: EmbeddingBatch = await model_provider.embed_texts(ctx, texts)
    if len(batch.vectors) != len(chunks):
        raise ValueError("嵌入返回数量与切片数量不一致")

    entries: list[SearchEntry] = []
    for chunk, vector in zip(chunks, batch.vectors, strict=True):
        source_ref: SourceRef = to_source_ref(ref, chunk)
        entries.append(
            SearchEntry(
                ref=source_ref,
                embedding_config_id=batch.model_config_id,
                dimension=batch.dimension,
                embedding=vector,
                keyword_tokens=tokenize(chunk.text),
            )
        )
    return entries
