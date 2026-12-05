"""TXT / MD 切片：把全文变成带原文锚点的 TextChunk（Chunker 的 A 线实现）。

两种策略：
- LINES（TXT）：把有效行依次装进切片。
- SECTION（MD）：按标题分段，标题变化强制断片、不跨章节；段内再按 LINES 切。

每片的大小由 ``ChunkPolicy`` 决定：
- 行数上限 ``chunk_size`` 行，任何情况下都不超过；
- 字符预算 ``max_chars``：按行累积到预算就断片。DOCX / HTML / PDF 抽出来的正文常常
  「一段就是一行」，只按行数限制会让一整篇文档落进一个切片——问答时一条证据就是整篇文档，
  既撑爆上下文，引用定位也失去意义。所以默认同时启用字符预算；
- 超过预算的单行按字符切，优先在句末标点处断开；
- 相邻切片之间保留一段重叠：字符预算开启时按字符口径收 ``max_chars // 8`` 个字符，
  ``chunk_overlap`` 行是重叠的下限；预算关闭时按 ``chunk_overlap`` 行重叠，
  避免答案恰好落在切口上。

chunk_id 不在这层算：TextChunk 契约只有 chunk_no，映射成 SourceRef 时才用 uuid5 稳定推导。
"""

from __future__ import annotations

import re
from uuid import UUID

from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import Chunker, ChunkPolicy, ParsedContent, TextChunk, chunk_id_for
from pyknora.contracts.knowledge import SourceRef, VersionRef

from .parsing import headings_of

_PUNCT_ONLY = re.compile(r"^\W+$")
# 超长行按字符切时优先断在这些句末标点之后。
_SENTENCE_ENDS = "。！？；!?;"


def _meaningful(text: str) -> bool:
    """跳过空行与纯标点行；中文也按 \\u4e00-\\u9fff 计入有效字符。"""
    return bool(text.strip()) and _PUNCT_ONLY.fullmatch(text.strip()) is None


Unit = tuple[int, str]
"""切片的最小单位：(原行号, 文本片段)。一行可能被切成多个片段，它们共用同一个行号。"""


def _split_long_line(line: str, max_chars: int, overlap: int) -> list[str]:
    """把超过字符预算的一行切成若干片段：每段不超过预算，优先在句末标点处断开。

    切完一段后从「段尾往前 overlap 个字符」处开始下一段，保证相邻片段有重叠；
    ``overlap`` 必须小于 ``max_chars``，否则起点无法前进。
    """
    pieces: list[str] = []
    start = 0
    while start < len(line):
        end = min(start + max_chars, len(line))
        if end < len(line):
            # 只在预算的后半段里找标点，避免切出过短的片段。
            window_start = start + max_chars // 2
            cut = max(line.rfind(mark, window_start, end) for mark in _SENTENCE_ENDS)
            if cut >= window_start:
                end = cut + 1
        pieces.append(line[start:end])
        if end >= len(line):
            break
        start = max(end - overlap, start + 1)
    return pieces


def _units_from_pairs(pairs: list[tuple[int, str]], policy: ChunkPolicy) -> list[Unit]:
    """(原行号, 行文本) → 切片最小单位；启用字符预算时，超长行先按字符切开。"""
    units: list[Unit] = []
    for number, line in pairs:
        if not _meaningful(line):
            continue
        budget = policy.max_chars
        if budget > 0 and len(line) > budget:
            units.extend((number, piece) for piece in _split_long_line(line, budget, budget // 8))
        else:
            units.append((number, line))
    return units


def _units(lines: list[str], policy: ChunkPolicy) -> list[Unit]:
    """有效行 → 切片最小单位（按全文行号编号）。"""
    return _units_from_pairs(list(enumerate(lines, start=1)), policy)


def _pack(units: list[Unit], policy: ChunkPolicy) -> list[list[Unit]]:
    """把最小单位依次装进切片：不超过行数上限；启用字符预算时累积到预算即断片。

    相邻切片的重叠：字符预算开启时先按字符口径（``max_chars // 8``）从本片尾部往前收；
    ``chunk_overlap``（行）是重叠的下限——管理员明确要求重叠 N 行时至少带上 N 行，
    默认值 0 不改变原有行为。预算关闭时才纯按行数口径重叠。
    """
    budget = policy.max_chars
    overlap_chars = budget // 8 if budget > 0 else 0
    packed: list[list[Unit]] = []
    start = 0
    while start < len(units):
        size = 0
        end = start
        while end < len(units) and end - start < policy.chunk_size:
            addition = len(units[end][1]) + (1 if end > start else 0)  # 1 是行间换行
            if end > start and budget > 0 and size + addition > budget:
                break
            size += addition
            end += 1
        packed.append(units[start:end])
        if end == len(units):
            break
        if budget > 0:
            # 字符口径的重叠：从本片尾部往前收，收满 overlap 个字符为止。
            # 至少前进一个单位，否则单片只有一个超长单位时会原地打转。
            next_start = end - 1
            carried = len(units[next_start][1])
            while (
                next_start - 1 > start
                and carried + len(units[next_start - 1][1]) + 1 <= overlap_chars
            ):
                next_start -= 1
                carried += len(units[next_start][1]) + 1
            if policy.chunk_overlap > 0:
                next_start = min(next_start, end - policy.chunk_overlap)
        else:
            next_start = end - policy.chunk_overlap
        start = max(next_start, start + 1)
    return packed


class TextChunker(Chunker):
    """按 ChunkPolicy 切片；行数与字符预算任一到达即断片。"""

    async def chunk(
        self, ctx: AuthContext, parsed: ParsedContent, policy: ChunkPolicy
    ) -> list[TextChunk]:
        if policy.strategy == "SECTION":
            return self._by_section(parsed, policy)
        return self._by_lines(parsed.text, policy)

    def _by_lines(self, text: str, policy: ChunkPolicy) -> list[TextChunk]:
        return [
            _to_chunk(window, chunk_no)
            for chunk_no, window in enumerate(_pack(_units(text.splitlines(), policy), policy))
        ]

    def _by_section(self, parsed: ParsedContent, policy: ChunkPolicy) -> list[TextChunk]:
        lines = parsed.text.splitlines()
        marks = headings_of(parsed.text)  # [(行号, 层级, 标题)]
        if not marks:
            return self._by_lines(parsed.text, policy)

        out: list[TextChunk] = []

        def emit(pairs: list[tuple[int, str]], section_path: list[str], anchor: str) -> None:
            for window in _pack(_units_from_pairs(pairs, policy), policy):
                out.append(
                    TextChunk(
                        chunk_no=len(out),
                        text="\n".join(text for _, text in window),
                        line_start=window[0][0],
                        line_end=window[-1][0],
                        section_path=list(section_path),
                        anchor=anchor,
                    )
                )

        # 首个标题之前的引言也是正文：单独成「前言」切片，不能丢。
        first_mark = marks[0][0]
        preamble = [(no, lines[no - 1]) for no in range(1, first_mark)]
        emit(preamble, ["前言"], "前言")

        headings: list[str] = []
        for idx, (mark_line, level, title) in enumerate(marks):
            headings = headings[: level - 1] + [title]
            section_end = marks[idx + 1][0] - 1 if idx + 1 < len(marks) else len(lines)
            # 标题行本身纳入切片正文，关键词检索才能命中标题。
            body = [(no, lines[no - 1]) for no in range(mark_line, section_end + 1)]
            emit(body, headings, title)
        return out


def _to_chunk(window: list[Unit], chunk_no: int) -> TextChunk:
    return TextChunk(
        chunk_no=chunk_no,
        text="\n".join(text for _, text in window),
        line_start=window[0][0],
        line_end=window[-1][0],
    )


def to_source_ref(
    ref: VersionRef, chunk: TextChunk, generation_id: UUID | None = None
) -> SourceRef:
    """把 TextChunk 映射成 SourceRef；chunk_id 用 uuid5 稳定推导。

    切片按索引代次隔离：给了 generation_id 时 chunk_id 由「代次 + 版本 + 序号」
    推导，重建产生的新代次不会覆盖旧代次正文与引用。
    """
    return SourceRef(
        **ref.model_dump(), chunk_id=chunk_id_for(generation_id, ref.version_id, chunk.chunk_no)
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
