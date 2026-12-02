"""切片测试：稳定性、重叠、章节不跨界、chunk_id 可复算。"""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from pyknora.contracts.enums import ActorType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy, ParsedContent
from pyknora.contracts.knowledge import VersionRef
from pyknora.modules.ingestion.chunking import NS, TextChunker, to_source_ref

FIXTURES = Path(__file__).resolve().parents[5] / "test-fixtures" / "documents"


@pytest.fixture
def ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid4(),
        workspace_id=uuid4(),
    )


@pytest.fixture
def ref() -> VersionRef:
    return VersionRef(workspace_id=uuid4(), kb_id=uuid4(), document_id=uuid4(), version_id=uuid4())


@pytest.mark.asyncio
async def test_chunk_lines_is_stable(ctx: AuthContext) -> None:
    text = (FIXTURES / "reimbursement_policy_v1.txt").read_text(encoding="utf-8")
    parsed = ParsedContent(
        text=text, source_type=SourceType.FILE, line_count=len(text.splitlines())
    )
    policy = ChunkPolicy(chunk_size=5, chunk_overlap=1, strategy="LINES")

    first = await TextChunker().chunk(ctx, parsed, policy)
    second = await TextChunker().chunk(ctx, parsed, policy)

    assert first == second
    assert [c.chunk_no for c in first] == list(range(len(first)))
    assert all(c.line_end >= c.line_start for c in first)


@pytest.mark.asyncio
async def test_chunk_lines_overlap(ctx: AuthContext) -> None:
    text = "\n".join(f"line {i}" for i in range(1, 11))
    parsed = ParsedContent(text=text, source_type=SourceType.FILE, line_count=10)
    policy = ChunkPolicy(chunk_size=4, chunk_overlap=2, strategy="LINES")

    chunks = await TextChunker().chunk(ctx, parsed, policy)

    # 每片 4 行，下一片回退 2 行：第一片 [1,4]，第二片 [3,6]
    assert chunks[0].line_start == 1 and chunks[0].line_end == 4
    assert chunks[1].line_start == 3 and chunks[1].line_end == 6
    assert "line 3" in chunks[0].text and "line 3" in chunks[1].text


@pytest.mark.asyncio
async def test_chunk_section_does_not_cross_headings(ctx: AuthContext) -> None:
    text = (FIXTURES / "tech_manual_v1.md").read_text(encoding="utf-8")
    parsed = ParsedContent(
        text=text, source_type=SourceType.FILE, line_count=len(text.splitlines())
    )
    policy = ChunkPolicy(chunk_size=20, chunk_overlap=0, strategy="SECTION")

    chunks = await TextChunker().chunk(ctx, parsed, policy)

    assert len(chunks) >= 2
    anchors = {c.anchor for c in chunks}
    assert len(anchors) == len(chunks), "每片只属于一个章节，不跨标题"
    for chunk in chunks:
        assert chunk.section_path, "SECTION 策略必须带 section_path"
        assert chunk.anchor, "SECTION 策略必须带 anchor"
        assert any(chunk.anchor in path for path in [chunk.section_path])


def test_chunk_policy_rejects_overlap_ge_size() -> None:
    with pytest.raises(ValidationError):
        ChunkPolicy(chunk_size=5, chunk_overlap=5, strategy="LINES")


def test_to_source_ref_is_stable(ref: VersionRef, ctx: AuthContext) -> None:
    import asyncio

    parsed = ParsedContent(text="a\nb\nc", source_type=SourceType.FILE, line_count=3)
    policy = ChunkPolicy(chunk_size=2, chunk_overlap=0, strategy="LINES")
    chunks = asyncio.run(TextChunker().chunk(ctx, parsed, policy))

    source_refs = [to_source_ref(ref, c) for c in chunks]
    again = [to_source_ref(ref, c) for c in chunks]

    assert source_refs == again
    assert all(isinstance(s.chunk_id, UUID) for s in source_refs)
    assert len({s.chunk_id for s in source_refs}) == len(source_refs)


def test_namespace_is_fixed() -> None:
    assert NS == UUID("9c4f2a1e-7b3d-4f60-9a2c-1d5e8f7b6a43")
