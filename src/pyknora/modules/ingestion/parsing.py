"""TXT / MD 解析：把原始字节变成全文 + 行数（DocumentParser 的 A 线实现）。

行级锚点留给 chunking 阶段的 Chunker 处理：ParsedContent 契约里只有全文，没有逐行结构。
PDF / DOCX / HTML / URL 本期不做，显式抛错，不静默吞掉。
"""

from __future__ import annotations

import re

from pyknora.contracts.enums import SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import DocumentParser, ParsedContent

MAX_FILE_BYTES = 30 * 1024 * 1024

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class ParseError(ValueError):
    """解析失败：空文件、超限、非 UTF-8，或未支持的格式。"""


class TextParser(DocumentParser):
    """TXT / MD 解析器；source_type 为 FILE 时按 UTF-8 全文解码。"""

    async def parse(self, ctx: AuthContext, raw: bytes, source_type: SourceType) -> ParsedContent:
        if source_type is not SourceType.FILE:
            raise ParseError(f"本期不支持的来源类型：{source_type!r}")
        if not raw:
            raise ParseError("空文件不予处理")
        if len(raw) > MAX_FILE_BYTES:
            raise ParseError(f"文件超过 {MAX_FILE_BYTES} 字节上限")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParseError("文件不是合法 UTF-8 编码") from exc
        return ParsedContent(
            text=text,
            source_type=source_type,
            line_count=len(text.splitlines()),
        )


def headings_of(text: str) -> list[tuple[int, int, str]]:
    """返回 [(行号, 层级, 标题文字)]，供 Chunker 拼 section_path。

    行号从 1 开始；层级是 # 的个数（1~6）。
    """
    result: list[tuple[int, int, str]] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        match = _HEADING.match(raw)
        if match:
            result.append((line_no, len(match.group(1)), match.group(2).strip()))
    return result
