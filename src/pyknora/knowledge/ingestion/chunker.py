"""文本切片器（S-B4）。

把解析出的段落按规则切成契约 `DocumentChunk`，稳定键 `(version_id, chunk_ordinal)`。

核心验收点：**确定性**。`chunk_id` 由 `version_id + chunk_ordinal` 拼接生成，
绝不使用随机 uuid。同一版本、相同输入文本，无论重试多少次，切片的
`chunk_ordinal` 与 `chunk_id` 完全一致，从而保证「重试不重复、幂等可覆盖」。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from dataclasses import dataclass

from pyknora.contracts.common import SourceLocator
from pyknora.contracts.knowledge import DocumentChunk

from .parsers.text import ParsedParagraph, parse_text
from .parsers.detect import TextKind

# TXT 按行聚合时，每块容纳的最大非空行数。
TXT_LINES_PER_BLOCK = 20


@dataclass(frozen=True)
class ChunkRequest:
    """切片入参：版本定位 + 文本内容 + 类型。"""

    workspace_id: str
    kb_id: str
    document_id: str
    version_id: str
    content: str
    kind: TextKind


def chunk_text(req: ChunkRequest) -> list[DocumentChunk]:
    """把文本切片为契约 DocumentChunk 列表。

    确定性保证：chunk_ordinal 从 1 递增；chunk_id = f"chunk-{version_id}-{ordinal}"。
    空内容返回空列表。
    """
    paragraphs = parse_text(req.content, req.kind)

    # TXT：按「每 N 行 + 空行分段」聚合；MD：按空行段落切（每段即一片）。
    # 统一：先把段落按 chunk 聚合策略归并，再生成 DocumentChunk。
    blocks = _aggregate_blocks(paragraphs, req.kind)

    chunks: list[DocumentChunk] = []
    for ordinal, block in enumerate(blocks, start=1):
        line_start = block[0].line_start
        line_end = block[-1].line_end
        text = "\n\n".join(p.text for p in block)
        chunks.append(
            DocumentChunk(
                workspace_id=req.workspace_id,
                kb_id=req.kb_id,
                document_id=req.document_id,
                version_id=req.version_id,
                chunk_id=_make_chunk_id(req.version_id, ordinal),
                chunk_ordinal=ordinal,
                text=text,
                locator=SourceLocator(kind="TEXT_LINES", line_start=line_start, line_end=line_end),
            )
        )
    return chunks


def _make_chunk_id(version_id: str, ordinal: int) -> str:
    """确定性拼接 chunk_id（核心验收点：不用随机 uuid）。"""
    return f"chunk-{version_id}-{ordinal}"


def _aggregate_blocks(
    paragraphs: list[ParsedParagraph],
    kind: TextKind,
) -> list[list[ParsedParagraph]]:
    """把段落归并为切片块。

    - MD：每个段落独立成块。
    - TXT：按 TXT_LINES_PER_BLOCK 切块。段落内部若超过 20 行，先按 20 行拆分成
      子段；再按「空行分段」边界聚合成块（保留原始行号锚点）。
    """
    if kind == TextKind.MD:
        return [[p] for p in paragraphs]

    # 先把超长段落按 20 行拆成子段（保留原始行号）。
    pieces: list[ParsedParagraph] = []
    for p in paragraphs:
        text_lines = p.text.split("\n")
        for start in range(0, len(text_lines), TXT_LINES_PER_BLOCK):
            sub_lines = text_lines[start : start + TXT_LINES_PER_BLOCK]
            sub_start = p.line_start + start
            sub_end = sub_start + len(sub_lines) - 1
            pieces.append(
                ParsedParagraph(text="\n".join(sub_lines), line_start=sub_start, line_end=sub_end)
            )
    return [[p] for p in pieces]
