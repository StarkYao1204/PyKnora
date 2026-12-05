"""切片正文存储：写 ``document_chunks``、按 ``chunk_id`` 精确回读正文与 locator。

职责边界：
- 只写**自己模块的表**，不碰 ``search_entries``（向量与关键词归检索线）。
- 只依赖 ``contracts`` 与 SQLAlchemy；不 import 任何其他业务模块的实现。
- 写入接受外部 ``tx``（Worker 的 AsyncConnection 或测试里的 AsyncSession），
  本模块**不 commit、不 rollback**，事务边界永远在调用方。

为什么页码能算出来（关键设计）：
``TextChunk`` 契约里没有 ``page_no``，但 ``ParsedPage.char_start`` 记录了每页首字符
在全文中的偏移。于是用「切片在全文中的字符偏移 → 落在哪一页的 char_start 区间」
反推页码，不需要再改契约。
"""

from __future__ import annotations

import bisect
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.ingestion import ParsedContent, ParsedPage, TextChunk
from pyknora.contracts.knowledge import SourceLocator, SourceRef, VersionRef

from .chunking import to_source_ref
from .models import DocumentChunk


class ChunkStoreError(RuntimeError):
    """切片存储自身的配置或数据错误；对外统一转成带中文原因的异常。"""


@dataclass(frozen=True)
class ChunkRecord:
    """一条切片正文记录；读接口的返回形状。"""

    chunk_id: uuid.UUID
    text: str
    locator: SourceLocator


@dataclass(frozen=True)
class ActiveChunk:
    """索引迁移读取的生效切片：带完整引用与正文。"""

    ref: SourceRef
    text: str


def page_no_of(pages: list[ParsedPage], offset: int) -> int | None:
    """按字符偏移定位页码；没有页结构（TXT/MD）时返回 None。

    实现：在 ``pages[].char_start`` 上二分，找到最后一个 ``char_start <= offset`` 的页。
    页首偏移在解析时按页顺序累加，天然升序，所以二分成立。
    """
    if not pages:
        return None
    starts = [page.char_start for page in pages]
    index = bisect.bisect_right(starts, offset) - 1
    return pages[max(index, 0)].page_no


def build_locator(
    parsed: ParsedContent, chunk: TextChunk, offset: int, *, page_no: int | None = None
) -> SourceLocator:
    """把切片的锚点信息翻译成契约里的 ``SourceLocator``。

    优先级：PDF 页码 > 行号区间 > 章节路径 > 整篇兜底。

    这个顺序不是随意的：``SourceLocator`` 的校验器对每种 kind 有硬约束
    （``PDF_PAGE`` 必须有 page_no、``TEXT_LINES`` 必须同时有起止行、``SECTION``
    必须带非空 section_path），填错字段会直接抛 ValidationError。
    ``page_no`` 由调用方按切片的起止偏移算好传入（跨页切片要取覆盖更多的那页）；
    没传时退回按起始偏移定位。
    """
    if page_no is None:
        page_no = page_no_of(parsed.pages, offset)
    if page_no is not None:
        # PDF：前端要 page_no 才能跳页高亮；章节路径顺带存着用于面包屑。
        return SourceLocator(
            kind="PDF_PAGE",
            page_no=page_no,
            section_path=chunk.section_path,
            anchor=chunk.anchor,
        )
    if chunk.line_start is not None and chunk.line_end is not None:
        # TXT / HTML：用行号区间，前端按行高亮。
        return SourceLocator(
            kind="TEXT_LINES",
            line_start=chunk.line_start,
            line_end=chunk.line_end,
            section_path=chunk.section_path,
            anchor=chunk.anchor,
        )
    if chunk.section_path:
        # Markdown 且切片没带行号：退回章节路径。
        return SourceLocator(kind="SECTION", section_path=chunk.section_path, anchor=chunk.anchor)
    # 兜底：解析器没给任何锚点，用整篇行数兜住，保证 get_excerpt 永远能返回内容。
    return SourceLocator(kind="TEXT_LINES", line_start=1, line_end=max(1, parsed.line_count))


def locate_offset(parsed: ParsedContent, chunk: TextChunk, cursor: int) -> int:
    """求切片在全文中的字符偏移。

    从上次的位置（``cursor``）往后找，保证文档里重复出现的同一句话不会让多个切片
    指向同一处；找不到时退回 ``cursor``，不抛错 —— 宁可锚点退化，也不让整批入库失败。

    只给没有行号的切片兜底用：PDF 提取出的文本行尾是 CRLF，而切片正文用 LF 重拼，
    在全文里查找几乎总是失败，偏移会退化成估算并越积越偏。
    """
    found = parsed.text.find(chunk.text, cursor)
    return found if found >= 0 else cursor


def line_starts(text: str) -> list[int]:
    """全文每一行首字符的偏移（与 ``splitlines`` 同一口径）；下标 = 行号 - 1。"""
    starts: list[int] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        starts.append(offset)
        offset += len(line)
    return starts


def chunk_span(
    parsed: ParsedContent,
    chunk: TextChunk,
    lines: list[str],
    starts: list[int],
    cursor: int,
) -> tuple[int, int]:
    """切片在全文中的起止偏移。

    切片带着它在原文里的起止行号，行首偏移可以直接算出来，与行尾是 LF 还是 CRLF、
    中间有没有被跳过的空行都无关。行号与切片首行对不上（手工构造的数据）或没有行号时，
    才退回「在全文里查找」。
    """
    chunk_lines = chunk.text.splitlines()
    first, last = chunk.line_start, chunk.line_end
    if (
        chunk_lines
        and first is not None
        and last is not None
        and 1 <= first <= last <= len(lines)
        and lines[first - 1] == chunk_lines[0]
    ):
        return starts[first - 1], starts[last - 1] + len(lines[last - 1])
    start = locate_offset(parsed, chunk, cursor)
    return start, start + len(chunk.text)


def span_page_no(pages: list[ParsedPage], start: int, end: int) -> int | None:
    """切片跨越页边界时归覆盖字符更多的那一页；不跨页时就是起始页。

    带重叠的切片常常以「上一页的最后一行」开头，按起始偏移会把整片归给上一页；
    引用要跳转的是切片正文所在的页。
    """
    first = page_no_of(pages, start)
    last = page_no_of(pages, max(start, end - 1))
    if first is None or last is None or first == last:
        return first
    boundary = next(page.char_start for page in pages if page.page_no == last)
    return first if boundary - start >= end - boundary else last


class ChunkStore:
    """``document_chunks`` 的读写实现。"""

    def __init__(self, session_factory: sessionmaker[AsyncSession]) -> None:
        # 读接口要给 HTTP 请求用（content_reader 的回调），因此持有 session 工厂；
        # 写接口走外部传入的 tx，两者不共用连接。
        self._session_factory = session_factory

    async def save(
        self,
        tx: Any,
        ref: VersionRef,
        chunks: list[TextChunk],
        parsed: ParsedContent,
        generation_id: uuid.UUID | None = None,
    ) -> list[ChunkRecord]:
        """整版覆盖写入：先删该版本**该代次**旧切片，再批量插入本次结果。

        「先删后插」比 upsert 简单且结果确定：切片数变少时（例如文档被改短）不会
        残留上一轮的尾巴。写入范围按代次隔离，重建不会删掉旧代次正文。
        全程使用调用方 tx，不 commit。
        """
        records: list[ChunkRecord] = []
        rows: list[dict[str, Any]] = []
        cursor = 0
        lines = parsed.text.splitlines()
        starts = line_starts(parsed.text)

        for chunk in chunks:
            # chunk_id 复用 to_source_ref 的推导，保证与索引里的 chunk_id 完全一致。
            chunk_id = to_source_ref(ref, chunk, generation_id).chunk_id
            offset, end = chunk_span(parsed, chunk, lines, starts, cursor)
            cursor = end
            page_no = span_page_no(parsed.pages, offset, end)
            locator = build_locator(parsed, chunk, offset, page_no=page_no)
            records.append(ChunkRecord(chunk_id=chunk_id, text=chunk.text, locator=locator))
            rows.append(
                {
                    "chunk_id": chunk_id,
                    "workspace_id": ref.workspace_id,
                    "kb_id": ref.kb_id,
                    "document_id": ref.document_id,
                    "version_id": ref.version_id,
                    "generation_id": generation_id,
                    "chunk_no": chunk.chunk_no,
                    "text": chunk.text,
                    "locator": locator.model_dump(mode="json"),
                    "char_start": offset,
                    "char_end": end,
                }
            )

        # 无论本轮是否有切片都要先清旧数据：空文档重传时也要把上一轮正文清掉。
        scope = [DocumentChunk.version_id == ref.version_id]
        if generation_id is not None:
            scope.append(DocumentChunk.generation_id == generation_id)
        await tx.execute(delete(DocumentChunk).where(*scope))
        if rows:
            # 传 list[dict] 时 SQLAlchemy 走 executemany，一次往返写完整版。
            await tx.execute(insert(DocumentChunk), rows)
        return records

    async def read_chunk(
        self,
        workspace_id: uuid.UUID,
        chunk_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> ChunkRecord | None:
        """按 chunk_id 读单条正文；可附带版本校验，跨工作区/跨版本一律当不存在。"""
        async with self._session_factory() as db:
            row = await db.get(DocumentChunk, chunk_id)
        if row is None or row.workspace_id != workspace_id:
            return None
        if version_id is not None and row.version_id != version_id:
            return None
        try:
            locator = SourceLocator.model_validate(row.locator)
        except Exception as exc:  # noqa: BLE001 - 数据损坏要带中文原因抛出
            raise ChunkStoreError(
                f"切片 {chunk_id} 的 locator 非法（SourceLocator 校验失败）：{exc}"
            ) from exc
        return ChunkRecord(chunk_id=row.chunk_id, text=row.text, locator=locator)

    async def read_chunk_text(
        self,
        workspace_id: uuid.UUID,
        version_id: uuid.UUID,
        chunk_id: uuid.UUID,
    ) -> tuple[str, SourceLocator] | None:
        """``ContentReaderAdapter(read_chunk=...)`` 直接可用的回调形状。

        跨模块传参不能传 ``ChunkRecord``：``content_reader`` 属于 knowledge 模块，
        若它 import 了 ingestion 的类型，``lint-imports`` 的「模块互不导入」会挂。
        所以这里把记录拍平成 (正文, locator) 二元组，用 Python 内建类型跨越模块边界。
        """
        record = await self.read_chunk(workspace_id, chunk_id, version_id)
        if record is None:
            return None
        return record.text, record.locator

    async def read_chunks_by_version(self, version_id: uuid.UUID) -> list[ChunkRecord]:
        """按版本批量读（供调试与后续重建索引用）。"""
        async with self._session_factory() as db:
            rows = (
                await db.execute(
                    select(DocumentChunk)
                    .where(DocumentChunk.version_id == version_id)
                    .order_by(DocumentChunk.chunk_no.asc())
                )
            ).scalars()
            return [
                ChunkRecord(
                    chunk_id=row.chunk_id,
                    text=row.text,
                    locator=SourceLocator.model_validate(row.locator),
                )
                for row in rows
            ]

    async def list_active_chunks(
        self, workspace_id: uuid.UUID, kb_id: uuid.UUID
    ) -> list[ActiveChunk]:
        """列出知识库当前生效版本的全部切片，供换 Embedding 配置时重建索引。

        只读取 ``deleted_at IS NULL`` 且版本等于 ``active_version_id`` 的文档，
        与检索侧的生效口径一致；跨工作区不返回任何行。
        """
        async with self._session_factory() as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT c.workspace_id, c.kb_id, c.document_id, c.version_id, "
                            "       c.chunk_id, c.text "
                            "  FROM document_chunks c "
                            "  JOIN documents d "
                            "    ON d.document_id = c.document_id "
                            "   AND d.workspace_id = c.workspace_id "
                            " WHERE c.workspace_id = :ws AND c.kb_id = :kb "
                            "   AND d.deleted_at IS NULL AND d.active_version_id = c.version_id "
                            " ORDER BY c.document_id, c.chunk_no"
                        ),
                        {"ws": workspace_id, "kb": kb_id},
                    )
                )
                .mappings()
                .all()
            )
        return [
            ActiveChunk(
                ref=SourceRef(
                    workspace_id=row["workspace_id"],
                    kb_id=row["kb_id"],
                    document_id=row["document_id"],
                    version_id=row["version_id"],
                    chunk_id=row["chunk_id"],
                ),
                text=row["text"],
            )
            for row in rows
        ]
