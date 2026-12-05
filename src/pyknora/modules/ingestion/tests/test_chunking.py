"""切片测试：稳定性、重叠、章节不跨界、chunk_id 可复算。"""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from pyknora.contracts.enums import ActorType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import CHUNK_ID_NAMESPACE, ChunkPolicy, ParsedContent
from pyknora.contracts.knowledge import VersionRef
from pyknora.modules.ingestion.chunking import TextChunker, to_source_ref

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
async def test_markdown_preamble_and_heading_lines_are_in_chunks(ctx: AuthContext) -> None:
    """首个标题前的引言与标题行本身都必须进入切片正文，否则检索会丢内容。"""
    text = "这是前言第一行\n这是前言第二行\n# 总则\n第一条 适用范围。\n## 细则\n第二条 执行细节。"
    parsed = ParsedContent(
        text=text, source_type=SourceType.FILE, line_count=len(text.splitlines())
    )
    policy = ChunkPolicy(chunk_size=20, chunk_overlap=0, strategy="SECTION", max_chars=0)

    chunks = await TextChunker().chunk(ctx, parsed, policy)
    combined = "\n".join(chunk.text for chunk in chunks)

    assert "这是前言第一行" in combined
    assert "# 总则" in combined
    assert "第一条 适用范围。" in combined
    assert chunks[0].section_path == ["前言"]
    assert any(chunk.section_path == ["总则"] and "# 总则" in chunk.text for chunk in chunks)
    assert [chunk.chunk_no for chunk in chunks] == list(range(len(chunks)))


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
    assert CHUNK_ID_NAMESPACE == UUID("9c4f2a1e-7b3d-4f60-9a2c-1d5e8f7b6a43")


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid4(),
        workspace_id=uuid4(),
    )


def _parsed(text: str) -> ParsedContent:
    return ParsedContent(text=text, source_type=SourceType.FILE, line_count=len(text.splitlines()))


# ── 字符预算：不让一整篇文档落进一个切片 ──────────────────────────────────


def _policy(max_chars: int = 800) -> ChunkPolicy:
    return ChunkPolicy(chunk_size=400, chunk_overlap=0, strategy="LINES", max_chars=max_chars)


def _many_lines(count: int, chars: int = 60) -> str:
    return "\n".join(f"第{index}条 规程内容" + "细" * chars for index in range(count))


async def test_char_budget_splits_long_documents() -> None:
    """按行数永远切不开的长文档，按字符预算被切成多片，每片不超过预算。"""
    chunks = await TextChunker().chunk(_ctx(), _parsed(_many_lines(200)), _policy())
    assert len(chunks) > 10
    assert all(len(chunk.text) <= 800 for chunk in chunks)
    assert [chunk.chunk_no for chunk in chunks] == list(range(len(chunks)))
    # 行号锚点单调递增，且相邻切片有重叠。
    assert all(a.line_end < b.line_end for a, b in zip(chunks, chunks[1:], strict=False))
    assert any(b.line_start <= a.line_end for a, b in zip(chunks, chunks[1:], strict=False))


async def test_single_long_paragraph_is_split_at_sentence_ends() -> None:
    """DOCX / HTML 常常一段就是一行：超长行按字符切，优先在句末标点处断开。"""
    paragraph = "".join(
        f"这是第{index}句，说明设备编号 EQ-{index:03d} 的保养周期。" for index in range(300)
    )
    assert "\n" not in paragraph and len(paragraph) > 5000
    chunks = await TextChunker().chunk(_ctx(), _parsed(paragraph), _policy())
    assert len(chunks) >= 8
    assert all(len(chunk.text) <= 800 for chunk in chunks)
    # 每一片都以句号收尾（最后一片除外），而不是把一句话切成两半。
    assert all(chunk.text.endswith("。") for chunk in chunks[:-1])
    # 同一行被切成多片：行号相同。
    assert {chunk.line_start for chunk in chunks} == {1}


async def test_no_budget_keeps_pure_line_behaviour() -> None:
    """max_chars = 0：完全按行切，与改造前一致（兼容旧数据与既有测试）。"""
    policy = ChunkPolicy(chunk_size=2, chunk_overlap=0, strategy="LINES")
    chunks = await TextChunker().chunk(_ctx(), _parsed("一\n二\n三\n四"), policy)
    assert [chunk.text for chunk in chunks] == ["一\n二", "三\n四"]


async def test_default_policy_uses_character_budget() -> None:
    from pyknora.modules.ingestion.assembly import (
        DEFAULT_CHUNK_CHARS,
        DEFAULT_CHUNK_OVERLAP_CHARS,
        DEFAULT_POLICY,
    )

    assert DEFAULT_POLICY.max_chars == DEFAULT_CHUNK_CHARS == 800
    assert DEFAULT_CHUNK_OVERLAP_CHARS == 100
    chunks = await TextChunker().chunk(_ctx(), _parsed(_many_lines(120)), DEFAULT_POLICY)
    assert len(chunks) > 5 and all(len(chunk.text) <= 800 for chunk in chunks)


async def test_line_overlap_is_honoured_under_character_budget() -> None:
    """回归：字符预算开启时「重叠（行）」曾完全不生效——改它只影响指纹，不改变切片。"""
    parsed = ParsedContent(
        text="\n".join(
            f"第 {index} 行：这是一段用来测试切片重叠参数是否生效的正文内容。"
            for index in range(200)
        ),
        source_type=SourceType.FILE,
        line_count=200,
    )
    ctx = AuthContext(
        request_id=uuid4(), actor_type=ActorType.USER, actor_id=uuid4(), workspace_id=uuid4()
    )
    chunker = TextChunker()

    default = await chunker.chunk(
        ctx, parsed, ChunkPolicy(chunk_size=400, chunk_overlap=0, strategy="LINES", max_chars=800)
    )
    overlapping = await chunker.chunk(
        ctx, parsed, ChunkPolicy(chunk_size=400, chunk_overlap=5, strategy="LINES", max_chars=800)
    )
    assert [chunk.text for chunk in default] != [chunk.text for chunk in overlapping]
    # 默认按字符口径只带约一行；显式要求 5 行后，相邻切片至少共享 5 行。
    shared = set(overlapping[0].text.splitlines()) & set(overlapping[1].text.splitlines())
    assert len(shared) >= 5
    # 行数口径的重叠不会超过行数上限，内容也不会丢。
    emitted = {line for chunk in overlapping for line in chunk.text.splitlines()}
    assert all(line in emitted for line in parsed.text.splitlines())
