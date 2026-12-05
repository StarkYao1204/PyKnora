"""PDF 解析与页码定位回归：行尾 CRLF 下的偏移、短页保留、BOM 清除。

此前这几条路径没有测试覆盖，出过三个问题：
- 切片正文用 LF 重拼，在 pdfium 提取的全文（行尾 CRLF）里查找总是失败，偏移退化成估算并越积越偏；
- 原生文字不足阈值的短页被强制走识别，没配 OCR 时整页静默丢失；
- 带 BOM 的 Markdown 首个标题识别不到。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import ActorType, RecognitionSource, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import ChunkPolicy, ParsedContent, ParsedPage
from pyknora.modules.ingestion.chunk_store import (
    chunk_span,
    line_starts,
    span_page_no,
)
from pyknora.modules.ingestion.chunking import TextChunker
from pyknora.modules.ingestion.parsing import FileParser, ParseError, headings_of

WORDS = (
    "travel expense policy lodging limit per night meal allowance receipt approval manager".split()
)


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


def _line(page: int, index: int, length: int = 70) -> str:
    """每行带唯一标记，保证全文没有重复行，可以按行内容反查真实页码。"""
    text = f"P{page:02d}L{index:02d} "
    position = page * 131 + index * 17
    while len(text) < length:
        text += WORDS[position % len(WORDS)] + " "
        position += 5
    return text.strip()


def _make_pdf(pages: list[list[str]]) -> bytes:
    """手写最小 PDF：每页若干行 Helvetica 文本，带真实文字层。"""
    objects: list[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    font_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_refs = []
    for lines in pages:
        parts = ["BT", "/F1 11 Tf", "14 TL", "72 720 Td"]
        for index, line in enumerate(lines):
            escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            parts.append(f"({escaped}) Tj")
            if index < len(lines) - 1:
                parts.append("T*")
        parts.append("ET")
        stream = "\n".join(parts).encode("latin-1")
        content_id = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_refs.append((add(b""), content_id))
    pages_id = add(b"")
    for page_id, content_id in page_refs:
        objects[page_id - 1] = (
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode()
    kids = " ".join(f"{page_id} 0 R" for page_id, _ in page_refs)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_refs)} >>".encode()
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n".encode()
    out += f"startxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


def _rich_page(page: int, lines: int = 40) -> list[str]:
    return [_line(page, index) for index in range(lines)]


async def test_pdf_pages_are_parsed_in_order() -> None:
    parsed = await FileParser().parse(
        _ctx(), _make_pdf([_rich_page(1), _rich_page(2)]), SourceType.FILE
    )
    assert [page.page_no for page in parsed.pages] == [1, 2]
    assert {page.recognition for page in parsed.pages} == {RecognitionSource.NATIVE}
    assert parsed.notes == []


@pytest.mark.parametrize("page_count,lines_per_page", [(3, 30), (12, 36), (40, 60)])
async def test_pdf_chunk_page_numbers_stay_on_the_chunk(
    page_count: int, lines_per_page: int
) -> None:
    """每个切片标注的页码必须落在它实际跨越的页范围内，偏移与原文逐字符对齐。"""
    pages_input = [_rich_page(page, lines_per_page) for page in range(1, page_count + 1)]
    parsed = await FileParser().parse(_ctx(), _make_pdf(pages_input), SourceType.FILE)
    chunks = await TextChunker().chunk(
        _ctx(),
        parsed,
        ChunkPolicy(chunk_size=400, chunk_overlap=0, strategy="LINES", max_chars=800),
    )

    lines = parsed.text.splitlines()
    starts = line_starts(parsed.text)
    cursor = 0
    assert len(chunks) > page_count, "样本要足够长才能覆盖跨页切片"
    for chunk in chunks:
        start, end = chunk_span(parsed, chunk, lines, starts, cursor)
        cursor = end
        page_no = span_page_no(parsed.pages, start, end)
        chunk_pages = {int(line[1:3]) for line in chunk.text.splitlines()}
        assert page_no in chunk_pages, (
            f"切片 {chunk.chunk_no} 标注第 {page_no} 页，实际跨页 {chunk_pages}"
        )
        # 偏移精确：用起止偏移从全文截出来的，正好是原文里对应的行范围。
        assert parsed.text[start:].startswith(chunk.text.splitlines()[0])
        assert parsed.text[:end].endswith(chunk.text.splitlines()[-1])


async def test_pdf_chunk_offsets_do_not_drift_across_pages() -> None:
    """回归：行尾 CRLF 曾让每个切片的偏移估算越积越偏（60 页时末片偏约 5 页）。"""
    pages_input = [_rich_page(page, 60) for page in range(1, 61)]
    parsed = await FileParser().parse(_ctx(), _make_pdf(pages_input), SourceType.FILE)
    chunks = await TextChunker().chunk(
        _ctx(),
        parsed,
        ChunkPolicy(chunk_size=400, chunk_overlap=0, strategy="LINES", max_chars=800),
    )

    lines = parsed.text.splitlines()
    starts = line_starts(parsed.text)
    cursor = 0
    for chunk in chunks:
        start, end = chunk_span(parsed, chunk, lines, starts, cursor)
        cursor = end
        # 偏移精确：切片首行正好落在算出来的起始偏移上。
        assert parsed.text.startswith(chunk.text.splitlines()[0], start)


async def test_short_pdf_page_keeps_its_native_text() -> None:
    """回归：原生文字不足阈值的页（结尾页、分隔页）在没有 OCR 时也不该整页丢失。"""
    pages = [_rich_page(1, 40), ["The end."], _rich_page(3, 40)]
    parsed = await FileParser().parse(_ctx(), _make_pdf(pages), SourceType.FILE)

    assert [page.page_no for page in parsed.pages] == [1, 2, 3]
    assert "The end." in parsed.text
    assert parsed.notes == [], "有原生文字的页不算跳过，不该产生提示"


async def test_pages_without_any_text_are_reported_not_silently_dropped() -> None:
    """整页没有任何文字（空白页）只能跳过，但页号要进提示，随任务详情告诉用户。"""
    rich = _rich_page(1, 40)
    blank = ["   "]  # 只有空白：没有有效字符，也没有可识别的内容
    parsed = await FileParser().parse(
        _ctx(), _make_pdf([rich, blank, _rich_page(3, 40)]), SourceType.FILE
    )

    assert [page.page_no for page in parsed.pages] == [1, 3]
    assert len(parsed.notes) == 1
    assert "共 3 页" in parsed.notes[0] and "第 2 页" in parsed.notes[0]


async def test_all_blank_pdf_fails_with_a_clear_message() -> None:
    with pytest.raises(ParseError, match="整篇没有可提取的文字层"):
        await FileParser().parse(_ctx(), _make_pdf([["   "]]), SourceType.FILE)


async def test_utf8_bom_is_stripped_from_text_and_markdown() -> None:
    """回归：BOM 曾留在正文首字符，导致第一行的 Markdown 标题识别不到。"""
    body = "# 报销制度\n\n住宿费每晚上限六百元，餐补每日一百元。\n"
    parsed = await FileParser().parse(_ctx(), b"\xef\xbb\xbf" + body.encode(), SourceType.FILE)

    assert not parsed.text.startswith("\ufeff")
    assert parsed.text.startswith("# 报销制度")
    assert len(headings_of(parsed.text)) == 1

    plain = await FileParser().parse(_ctx(), body.encode(), SourceType.FILE)
    assert parsed.text == plain.text


def test_span_page_no_picks_the_page_covering_more_of_the_chunk() -> None:
    pages = [
        ParsedPage(page_no=1, text="a" * 100, char_start=0),
        ParsedPage(page_no=2, text="b" * 100, char_start=102),
    ]
    # 以第 1 页最后一行开头的跨页切片，正文主要在第 2 页：应归第 2 页。
    assert span_page_no(pages, 90, 180) == 2
    # 正文主要在第 1 页：归第 1 页。
    assert span_page_no(pages, 20, 110) == 1
    # 不跨页：就是所在页。
    assert span_page_no(pages, 130, 160) == 2


def test_chunk_span_uses_line_numbers_not_substring_search() -> None:
    """全文行尾是 CRLF、切片用 LF 重拼时，按行号算偏移依然精确。"""
    text = "第一行\r\n\r\n第三行\r\n"
    parsed = ParsedContent(text=text, source_type=SourceType.FILE, line_count=3)
    starts = line_starts(text)
    lines = text.splitlines()
    chunk_lines = text.splitlines()[0:3:2]  # 第一行、第三行（跳过空行）
    from pyknora.contracts.ingestion import TextChunk

    chunk = TextChunk(chunk_no=0, text="\n".join(chunk_lines), line_start=1, line_end=3)
    assert chunk.text not in parsed.text, "前提：切片正文不是全文的子串"
    start, end = chunk_span(parsed, chunk, lines, starts, 0)
    assert parsed.text[start:end] == "第一行\r\n\r\n第三行"
