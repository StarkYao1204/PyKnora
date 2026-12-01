"""TXT / MD 文本解析（带行号锚点）。

输出「段落」列表，每段记录起始/结束行号，供切片器生成带 `SourceLocator` 的切片。
解析是确定性的：相同输入文本，任意次数解析，段落与行号完全一致。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .detect import TextKind


@dataclass(frozen=True)
class ParsedParagraph:
    """一个解析出的段落，携带行号锚点（1-based，含端点）。"""

    text: str
    line_start: int
    line_end: int


def parse_text(content: str, kind: TextKind) -> list[ParsedParagraph]:
    """把文本解析为段落列表。

    - TXT：按空行分段；段落内部保留换行（原样）。
    - MD：按空行分隔段落（与 TXT 一致的最小实现），不做 Markdown 语法结构化。

    行号从 1 开始。空内容返回空列表。
    """
    if kind not in (TextKind.TXT, TextKind.MD):
        # 本期只支持 TXT/MD，理论上 detect_kind 已拦截；这里防御性兜底。
        raise ValueError(f"unsupported kind: {kind}")

    if content == "":
        return []

    # 统一按空行切段：保留行号锚点。
    lines = content.split("\n")
    paragraphs: list[ParsedParagraph] = []
    current_lines: list[str] = []
    current_start = 1

    for idx, line in enumerate(lines, start=1):
        is_blank = line.strip() == ""
        if is_blank:
            if current_lines:
                paragraphs.append(_build(current_lines, current_start, idx - 1))
                current_lines = []
            # 空白行不计入段落，也不推进段落起点（下一段起点由下一个非空行决定）
            current_start = idx + 1
        else:
            if not current_lines:
                current_start = idx
            current_lines.append(line)

    if current_lines:
        paragraphs.append(_build(current_lines, current_start, len(lines)))

    return paragraphs


def _build(current_lines: list[str], line_start: int, line_end: int) -> ParsedParagraph:
    return ParsedParagraph(text="\n".join(current_lines), line_start=line_start, line_end=line_end)
