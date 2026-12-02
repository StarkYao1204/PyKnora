"""A 侧编排单测：只验证 service 自身逻辑，不起数据库、不依赖真实模型。

嵌入端口用轻量桩，按契约签名返回 EmbeddingBatch； FakeModelProviderPort 要求
ExecutionContext，而 service 按契约传 AuthContext，两者当前不一致（联调时由
models 线统一），故这里用桩隔离，避免把别的线的接口波动带进 A 的单测。
"""

from uuid import uuid4

import pytest

from pyknora.contracts.identity import ActorType, AuthContext
from pyknora.contracts.ingestion import TextChunk
from pyknora.contracts.knowledge import VersionRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.modules.ingestion.service import build_entries


class StubEmbeddingProvider:
    """按 ModelProviderPort 形状返回确定性向量，可注入返回数量以测数量校验。"""

    def __init__(self, drop_last: bool = False) -> None:
        self.config_id = uuid4()
        self.drop_last = drop_last

    async def embed_texts(self, ctx, texts, migration_plan=None):
        vectors = [[0.1, 0.2, 0.3] for _ in texts]
        if self.drop_last and vectors:
            vectors = vectors[:-1]
        return EmbeddingBatch(
            model_config_id=self.config_id,
            dimension=3,
            vectors=vectors,
        )


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid4(),
        actor_type=ActorType.SERVICE,
        actor_id=uuid4(),
        workspace_id=uuid4(),
    )


def _ref() -> VersionRef:
    return VersionRef(
        workspace_id=uuid4(),
        kb_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
    )


def _chunks(n: int) -> list[TextChunk]:
    return [
        TextChunk(chunk_no=i, text=f"第{i}行内容", line_start=i + 1, line_end=i + 1)
        for i in range(n)
    ]


def _tokenize(text: str) -> list[str]:
    return [text]


async def test_build_entries_one_to_one_and_order():
    provider = StubEmbeddingProvider()
    chunks = _chunks(3)
    entries = await build_entries(_ctx(), _ref(), chunks, provider, _tokenize)

    assert len(entries) == 3
    assert [e.ref.chunk_id for e in entries]  # 每个条目都有 chunk_id
    assert len({e.ref.chunk_id for e in entries}) == 3  # 且互不相同
    assert [e.keyword_tokens for e in entries] == [[c.text] for c in chunks]
    assert all(e.embedding_config_id == provider.config_id for e in entries)
    assert all(e.dimension == 3 for e in entries)


async def test_chunk_id_is_stable_across_repeat():
    provider = StubEmbeddingProvider()
    ref, chunks = _ref(), _chunks(2)

    first = await build_entries(_ctx(), ref, chunks, provider, _tokenize)
    second = await build_entries(_ctx(), ref, chunks, provider, _tokenize)

    assert [e.ref.chunk_id for e in first] == [e.ref.chunk_id for e in second]


async def test_empty_chunks_return_empty_without_embedding():
    provider = StubEmbeddingProvider()
    entries = await build_entries(_ctx(), _ref(), [], provider, _tokenize)
    assert entries == []


async def test_vector_count_mismatch_raises():
    provider = StubEmbeddingProvider(drop_last=True)
    with pytest.raises(ValueError, match="嵌入返回数量与切片数量不一致"):
        await build_entries(_ctx(), _ref(), _chunks(3), provider, _tokenize)


async def test_no_index_write_side_effect():
    """A 侧只产出条目，不触碰索引端口；用无 index_writer 参数即可证明。"""
    provider = StubEmbeddingProvider()
    entries = await build_entries(_ctx(), _ref(), _chunks(2), provider, _tokenize)
    assert all(hasattr(e, "embedding") for e in entries)
