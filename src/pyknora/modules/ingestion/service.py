"""入库流水线 A 侧编排：解析 → 切片 → 嵌入 → 构造条目 → 写索引。

边界：
- A 自己持有 ``IndexWritePort`` 调用权，直接把带向量的条目写进索引
  （"索引归 A" 口径；早期设计里"归 B"的假设已废弃）。
- 分词函数由调用方注入（``tokenize``），A 不 import retrieval 模块的实现：
  索引与查询必须用同一套分词，但那套实现归 C，跨模块直接 import 违反协作红线。

事务：本模块不 commit、不 rollback。事务边界在调用方（Worker / 上层编排）。
``upsert_pending`` 内部也不 commit；失败由外层统一回滚。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from uuid import UUID

from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import TextChunk
from pyknora.contracts.knowledge import AttemptRef, SourceRef, VersionRef
from pyknora.contracts.models import EmbeddingBatch, ModelProviderPort
from pyknora.contracts.retrieval import IndexWritePort, SearchEntry

from .chunking import to_source_ref

# 分词器签名：给一段正文，返回关键词 token 列表。由调用方注入 retrieval 侧同一套实现。
Tokenizer = Callable[[str], list[str]]


async def build_entries(
    ctx: AuthContext,
    ref: VersionRef,
    chunks: Sequence[TextChunk],
    model_provider: ModelProviderPort,
    tokenize: Tokenizer,
    *,
    generation_id: UUID | None = None,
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
        source_ref: SourceRef = to_source_ref(ref, chunk, generation_id)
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


async def ingest_entries(
    ctx: AuthContext,
    ref: VersionRef,
    attempt: AttemptRef,
    generation_id: UUID,
    chunks: Sequence[TextChunk],
    model_provider: ModelProviderPort,
    tokenize: Tokenizer,
    index_writer: IndexWritePort,
    tx: object,
) -> int:
    """切片 → 嵌入 → 构造条目 → 幂等写索引，返回写入条数。

    Args:
        ctx: 可信身份上下文。
        ref: 文档版本四元组归属。
        attempt: 本次入库尝试；失效时写入端口会拒绝（条件更新防过期发布）。
        generation_id: 当前索引代次，写入端口据此落库。
        chunks: 已切片的有序文本块。
        model_provider: 注入的嵌入端口。
        tokenize: 注入的关键词分词器（与检索侧同一套）。
        index_writer: 注入的索引写入端口。
        tx: 调用方事务；本函数与写入端口都不 commit。

    Returns:
        实际写入的索引条目数。

    Raises:
        ValueError: 嵌入数量不符，或索引批次不满足写入端口的同构校验。
        DomainError: 尝试失效（INVALID_STATE）等端口侧拒绝。
    """
    entries = await build_entries(
        ctx, ref, chunks, model_provider, tokenize, generation_id=generation_id
    )
    # ★ upsert_pending 内部不 commit；提交/回滚都在调用方，失败时整批随事务回滚。
    #   真实 PostgresIndexWriter 还会注入 assert_current_attempt 回调在同一事务里锁定版本，
    #   FakeIndexWritePort 改用 valid_attempts 集合做门禁，两者语义一致。
    return await index_writer.upsert_pending(attempt, generation_id, entries, tx)
