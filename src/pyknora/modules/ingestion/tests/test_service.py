"""A 侧编排单测：验证嵌入 → 构造条目 → 写索引，不起真实数据库。

嵌入端口用轻量桩（FakeModelProviderPort 要 ExecutionContext，service 按契约传
AuthContext，两者当前不一致，故用桩隔离，见 service.py 注释）。
索引端口用真正的 FakeIndexWritePort：它有 attempt 门禁与稳定键幂等，
和真实 PostgresIndexWriter 语义一致。
"""

from uuid import uuid4

import pytest

from pyknora.contracts.identity import ActorType, AuthContext
from pyknora.contracts.ingestion import TextChunk
from pyknora.contracts.knowledge import AttemptRef, VersionRef
from pyknora.contracts.models import EmbeddingBatch
from pyknora.devtools.fakes.faults import FaultInjector, FaultRule
from pyknora.devtools.fakes.index_write import FakeIndexWritePort
from pyknora.modules.ingestion.service import build_entries, ingest_entries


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


def _attempt(ref: VersionRef) -> AttemptRef:
    """attempt 与 ref 共用工作区、target_id 指向版本，满足写入端口的门禁校验。"""
    return AttemptRef(
        workspace_id=ref.workspace_id,
        job_id=uuid4(),
        attempt_id=uuid4(),
        attempt_no=1,
        target_id=ref.version_id,
    )


async def test_ingest_entries_writes_to_index():
    provider, writer = StubEmbeddingProvider(), FakeIndexWritePort()
    ref = _ref()
    attempt = _attempt(ref)
    writer.set_valid_attempt(attempt)

    written = await ingest_entries(
        _ctx(), ref, attempt, uuid4(), _chunks(3), provider, _tokenize, writer, object()
    )

    assert written == 3
    assert len(writer.store.list_entries(workspace_id=ref.workspace_id)) == 3


async def test_ingest_entries_is_idempotent_on_repeat():
    """同版本同切片重投：稳定 chunk_id + 幂等 upsert，条数不增长。"""
    provider, writer = StubEmbeddingProvider(), FakeIndexWritePort()
    ref, generation_id = _ref(), uuid4()
    attempt = _attempt(ref)
    writer.set_valid_attempt(attempt)

    for _ in range(2):
        await ingest_entries(
            _ctx(), ref, attempt, generation_id, _chunks(3), provider, _tokenize, writer, object()
        )

    assert len(writer.store.list_entries(workspace_id=ref.workspace_id)) == 3


async def test_ingest_entries_rejects_stale_attempt():
    """尝试失效：写入端口抛 INVALID_STATE，索引里不落任何条目。"""
    provider, writer = StubEmbeddingProvider(), FakeIndexWritePort()
    ref = _ref()
    attempt = _attempt(ref)
    # 故意不 set_valid_attempt → 门禁判定为过期

    from pyknora.contracts.errors import ErrorCode  # ★ 局部导入，仅此一处用到

    with pytest.raises(Exception) as exc_info:
        await ingest_entries(
            _ctx(), ref, attempt, uuid4(), _chunks(2), provider, _tokenize, writer, object()
        )
    assert getattr(exc_info.value, "code", None) == ErrorCode.INVALID_STATE.value
    assert writer.store.list_entries(workspace_id=ref.workspace_id) == []


async def test_ingest_entries_fault_leaves_no_partial_index():
    """索引环节注入故障：抛错，store 无半成品。"""
    faults = FaultInjector()
    faults.add_rule(
        FaultRule(port="IndexWritePort", method="upsert_pending", error_code="UPSTREAM_UNAVAILABLE")
    )
    provider, writer = StubEmbeddingProvider(), FakeIndexWritePort(fault_injector=faults)
    ref = _ref()
    attempt = _attempt(ref)
    writer.set_valid_attempt(attempt)

    with pytest.raises(Exception):
        await ingest_entries(
            _ctx(), ref, attempt, uuid4(), _chunks(2), provider, _tokenize, writer, object()
        )
    assert writer.store.list_entries(workspace_id=ref.workspace_id) == []
