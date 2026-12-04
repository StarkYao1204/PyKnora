"""切片正文存储测试：写入、页码反推、幂等重跑、跨租户隔离与回调形状。"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import SourceType
from pyknora.contracts.ingestion import ParsedContent, ParsedPage, TextChunk
from pyknora.contracts.knowledge import VersionRef
from pyknora.modules.ingestion import models as ingestion_models  # noqa: F401
from pyknora.modules.ingestion.chunk_store import ChunkStore, build_locator, page_no_of
from pyknora.modules.ingestion.models import DocumentChunk
from pyknora.shared.db.base import Base


async def _make_factory() -> tuple:
    """建一个 sqlite 内存库并建好全表；返回 (engine, session_factory)。"""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


def _ref() -> VersionRef:
    return VersionRef(
        workspace_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
    )


def _paged_content() -> tuple[ParsedContent, list[TextChunk]]:
    """构造一份两页的「PDF 样式」解析结果，用于验证页码反推。"""
    page1, page2 = "第一页正文内容", "第二页正文内容"
    parsed = ParsedContent(
        text=f"{page1}\n\n{page2}",
        source_type=SourceType.FILE,
        line_count=2,
        pages=[
            ParsedPage(page_no=1, text=page1, char_start=0),
            ParsedPage(page_no=2, text=page2, char_start=len(page1) + 2),
        ],
    )
    chunks = [
        TextChunk(chunk_no=0, text=page1, line_start=1, line_end=1),
        TextChunk(chunk_no=1, text=page2, line_start=2, line_end=2),
    ]
    return parsed, chunks


def test_page_no_of_uses_char_offset() -> None:
    """页码按 char_start 二分反推：偏移落在哪一页区间就归哪一页。"""
    _, chunks = _paged_content()
    parsed, _ = _paged_content()
    assert page_no_of(parsed.pages, 0) == 1
    assert page_no_of(parsed.pages, 3) == 1
    assert page_no_of(parsed.pages, len(chunks[0].text) + 2) == 2
    assert page_no_of(parsed.pages, 9999) == 2
    # 没有页结构（TXT/MD）时返回 None，由调用方降级到行号锚点。
    assert page_no_of([], 0) is None


def test_build_locator_prefers_pdf_page_then_lines() -> None:
    """有页结构用 PDF_PAGE，没有则退化到 TEXT_LINES，两者都不能被校验器拒绝。"""
    parsed, chunks = _paged_content()
    pdf_locator = build_locator(parsed, chunks[0], 0)
    assert pdf_locator.kind == "PDF_PAGE"
    assert pdf_locator.page_no == 1

    plain = ParsedContent(text="一\n二", source_type=SourceType.FILE, line_count=2)
    line_locator = build_locator(
        plain, TextChunk(chunk_no=0, text="一", line_start=1, line_end=1), 0
    )
    assert line_locator.kind == "TEXT_LINES"
    assert (line_locator.line_start, line_locator.line_end) == (1, 1)


def test_build_locator_falls_back_when_no_anchor() -> None:
    """完全没锚点时用整篇行数兜底，保证引用接口永远能返回内容。"""
    parsed = ParsedContent(text="一\n二\n三", source_type=SourceType.FILE, line_count=3)
    locator = build_locator(parsed, TextChunk(chunk_no=0, text="一"), 0)
    assert locator.kind == "TEXT_LINES"
    assert (locator.line_start, locator.line_end) == (1, 3)


async def test_save_then_read_roundtrip_and_idempotent() -> None:
    """写入后可精确回读；同版本重跑行数不翻倍（先删后插）。"""
    engine, factory = await _make_factory()
    try:
        ref = _ref()
        parsed, chunks = _paged_content()
        generation_id = uuid.uuid4()
        store = ChunkStore(factory)

        async with factory() as db:
            conn = await db.connection()
            records = await store.save(conn, ref, chunks, parsed, generation_id)
            await db.commit()
        assert len(records) == 2
        assert records[1].locator.page_no == 2

        async with factory() as db:
            count = (await db.execute(select(func.count()).select_from(DocumentChunk))).scalar_one()
        assert count == 2

        # 重跑同一版本同一代次：先删后插，行数保持不变。
        async with factory() as db:
            conn = await db.connection()
            await store.save(conn, ref, chunks, parsed, generation_id)
            await db.commit()
        assert len(await store.read_chunks_by_version(ref.version_id)) == 2
    finally:
        await engine.dispose()


async def test_read_chunk_isolates_other_workspace() -> None:
    """跨租户读返回 None（不区分"不存在"与"无权"，避免探测）。"""
    engine, factory = await _make_factory()
    try:
        ref = _ref()
        parsed, chunks = _paged_content()
        generation_id = uuid.uuid4()
        store = ChunkStore(factory)
        async with factory() as db:
            conn = await db.connection()
            records = await store.save(conn, ref, chunks, parsed, generation_id)
            await db.commit()

        hit = await store.read_chunk(ref.workspace_id, records[0].chunk_id)
        assert hit is not None and hit.text == "第一页正文内容"
        assert await store.read_chunk(uuid.uuid4(), records[0].chunk_id) is None
        # 版本不匹配的切片按不存在处理。
        assert await store.read_chunk(ref.workspace_id, records[0].chunk_id, uuid.uuid4()) is None
    finally:
        await engine.dispose()


async def test_read_chunk_text_matches_content_reader_callback_shape() -> None:
    """回调形状必须是 (正文, locator) 二元组：content_reader 属于别的模块，
    不能跨模块传 ChunkRecord（否则 lint-imports 的模块互不导入会报错）。"""
    engine, factory = await _make_factory()
    try:
        ref = _ref()
        parsed, chunks = _paged_content()
        generation_id = uuid.uuid4()
        store = ChunkStore(factory)
        async with factory() as db:
            conn = await db.connection()
            records = await store.save(conn, ref, chunks, parsed, generation_id)
            await db.commit()

        pair = await store.read_chunk_text(ref.workspace_id, ref.version_id, records[0].chunk_id)
        assert pair is not None
        text, locator = pair
        assert text == "第一页正文内容"
        assert locator.kind == "PDF_PAGE"
        assert (
            await store.read_chunk_text(uuid.uuid4(), ref.version_id, records[0].chunk_id) is None
        )
    finally:
        await engine.dispose()


async def test_save_with_no_chunks_clears_previous_rows() -> None:
    """文档改短导致切片归零时，旧正文必须被清掉。

    否则引用仍能按旧 chunk_id 读到已不存在的段落 —— 这正是"先删后插"而非
    upsert 的原因。
    """
    engine, factory = await _make_factory()
    try:
        ref = _ref()
        parsed, chunks = _paged_content()
        generation_id = uuid.uuid4()
        store = ChunkStore(factory)
        async with factory() as db:
            conn = await db.connection()
            await store.save(conn, ref, chunks, parsed, generation_id)
            await db.commit()
        assert len(await store.read_chunks_by_version(ref.version_id)) == 2

        async with factory() as db:
            conn = await db.connection()
            await store.save(conn, ref, [], parsed, generation_id)
            await db.commit()
        assert await store.read_chunks_by_version(ref.version_id) == []
    finally:
        await engine.dispose()
