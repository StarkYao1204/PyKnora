"""TXT / MD 切片：把全文变成带原文锚点的 TextChunk（Chunker 的 A 线实现）。

两种策略：
- LINES（TXT）：按行累积到 chunk_size 行，下一片从上一片尾部取 chunk_overlap 行重叠。
- SECTION（MD）：按标题分段，标题变化强制断片、不跨章节；段内再按 LINES 切。

chunk_id 不在这层算：TextChunk 契约只有 chunk_no，映射成 SourceRef 时才用 uuid5 稳定推导。
"""

from __future__ import annotations

import re
import uuid
from uuid import uuid5

from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import Chunker, ChunkPolicy, ParsedContent, TextChunk
from pyknora.contracts.knowledge import SourceRef, VersionRef

from .parsing import headings_of

NS = uuid.UUID("9c4f2a1e-7b3d-4f60-9a2c-1d5e8f7b6a43")

_PUNCT_ONLY = re.compile(r"^\W+$")


def _meaningful(text: str) -> bool:
    """跳过空行与纯标点行；中文也按 \u4e00-\u9fff 计入有效字符。"""
    return bool(text.strip()) and _PUNCT_ONLY.fullmatch(text.strip()) is None


class TextChunker(Chunker):
    """按 ChunkPolicy 切片；chunk_size / chunk_overlap 的单位是行。"""

    async def chunk(
        self, ctx: AuthContext, parsed: ParsedContent, policy: ChunkPolicy
    ) -> list[TextChunk]:
        if policy.strategy == "SECTION":
            return self._by_section(parsed, policy)
        return self._by_lines(parsed.text, policy)

    def _by_lines(self, text: str, policy: ChunkPolicy) -> list[TextChunk]:
        lines = text.splitlines()
        # 只保留有效行，但保留原行号：[(行号, 内容)]
        kept = [(no, line) for no, line in enumerate(lines, start=1) if _meaningful(line)]
        if not kept:
            return []

        out: list[TextChunk] = []
        start = 0
        chunk_no = 0
        while start < len(kept):
            end = min(start + policy.chunk_size, len(kept))
            window = kept[start:end]
            out.append(
                TextChunk(
                    chunk_no=chunk_no,
                    text="\n".join(line for _, line in window),
                    line_start=window[0][0],
                    line_end=window[-1][0],
                )
            )
            chunk_no += 1
            if end == len(kept):
                break
            start = end - policy.chunk_overlap

        return out

    def _by_section(self, parsed: ParsedContent, policy: ChunkPolicy) -> list[TextChunk]:
        lines = parsed.text.splitlines()
        marks = headings_of(parsed.text)  # [(行号, 层级, 标题)]
        if not marks:
            return self._by_lines(parsed.text, policy)

        out: list[TextChunk] = []
        chunk_no = 0
        headings: list[str] = []

        for idx, (mark_line, level, title) in enumerate(marks):
            headings = headings[: level - 1] + [title]
            section_end = marks[idx + 1][0] - 1 if idx + 1 < len(marks) else len(lines)
            # 段内正文：从标题下一行到本段结束，保留原行号
            body = [
                (no, line)
                for no, line in enumerate(lines, start=1)
                if mark_line < no <= section_end and _meaningful(line)
            ]
            if not body:
                continue
            start = 0
            while start < len(body):
                end = min(start + policy.chunk_size, len(body))
                window = body[start:end]
                out.append(
                    TextChunk(
                        chunk_no=chunk_no,
                        text="\n".join(line for _, line in window),
                        line_start=window[0][0],
                        line_end=window[-1][0],
                        section_path=list(headings),
                        anchor=title,
                    )
                )
                chunk_no += 1
                if end == len(body):
                    break
                start = end - policy.chunk_overlap

        return out


def to_source_ref(ref: VersionRef, chunk: TextChunk) -> SourceRef:
    """把 TextChunk 映射成 SourceRef；chunk_id 用 uuid5 稳定推导。"""
    return SourceRef(
        **ref.model_dump(),
        chunk_id=uuid5(NS, f"{ref.version_id}:{chunk.chunk_no}"),
    )


def chunk_policy_for(parsed: ParsedContent, policy: ChunkPolicy) -> ChunkPolicy:
    """按正文结构校正切片策略。

    PDF / DOCX 抽出来的文本没有 ``#`` 标题标记，若沿用 SECTION 策略，
    ``_by_section`` 会在找不到 headings 时静默回落到 ``_by_lines``。
    这里显式改成 LINES，让行为可预期，也避免每次入库都在日志里留一次"回落"。

    判定依据是「正文里有没有标题」而不是文件格式：``ParsedContent`` 里没有格式
    字段（``source_type`` 只有 FILE / URL），标题存在与否是唯一可靠信号。
    """
    if policy.strategy == "SECTION" and not headings_of(parsed.text):
        # ChunkPolicy 是 frozen 模型，必须用 model_copy 而不是直接赋值。
        return policy.model_copy(update={"strategy": "LINES"})
    return policy
