"""引用标记解析与逐条复核：剔除失效 / 越界 / 无正文引用（Q13 A）。"""

from __future__ import annotations

import uuid

from pyknora.contracts.knowledge import SourceExcerpt, SourceLocator, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.qa.citations import parse_markers, quote_hash_of, validate_citations


def _evidence(rank: int) -> Evidence:
    return Evidence(
        ref=SourceRef(
            workspace_id=uuid.uuid4(),
            kb_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            version_id=uuid.uuid4(),
            chunk_id=uuid.uuid4(),
        ),
        text=f"第 {rank} 条证据",
        locator=SourceLocator(kind="SECTION", section_path=[f"文档{rank}"]),
        title=f"文档{rank}",
        score=0.9,
        rank=rank,
    )


def test_parse_markers_deduplicates_and_keeps_order() -> None:
    assert parse_markers("甲[2] 乙[1] 丙[2] 越界[9]") == [2, 1, 9]
    assert parse_markers("没有引用") == []


async def test_validate_keeps_readable_and_drops_failed_items() -> None:
    items = [_evidence(1), _evidence(2)]
    read_calls: list[uuid.UUID] = []

    async def fetch(ref: SourceRef) -> SourceExcerpt:
        read_calls.append(ref.chunk_id)
        if ref.chunk_id == items[1].ref.chunk_id:
            raise RuntimeError("版本已失效")
        return SourceExcerpt(
            ref=ref,
            title=items[0].title,
            locator=items[0].locator,
            text=items[0].text,
        )

    citations = await validate_citations(items, [1, 2, 7], fetch)

    assert len(citations) == 1
    assert citations[0].rank == 1
    assert citations[0].quote_hash == quote_hash_of(items[0].text)
    assert citations[0].locator == items[0].locator
    # 越界的 [7] 不会去读原文。
    assert len(read_calls) == 2


async def test_blank_excerpt_is_dropped() -> None:
    item = _evidence(1)

    async def fetch(ref: SourceRef) -> SourceExcerpt:
        return SourceExcerpt(
            ref=ref,
            title=item.title,
            locator=item.locator,
            text="",
        )

    assert await validate_citations([item], [1], fetch) == []
