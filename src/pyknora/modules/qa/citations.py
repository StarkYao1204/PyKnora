"""引用标记解析与落库前逐条复核（Q13 A）。

回答里的 ``[n]`` 指向本次证据编号；每条都要在服务端重新读取原文
（实时二次鉴权：撤权 / 删除 / 版本失效都会失败），并计算正文的 SHA-256。
落库与推送只保留定位与哈希，绝不保存证据正文。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable

from pyknora.contracts.knowledge import SourceExcerpt, SourceRef
from pyknora.contracts.retrieval import CitationView, Evidence

_MARKER = re.compile(r"\[(\d{1,2})\]")

FetchExcerpt = Callable[[SourceRef], Awaitable[SourceExcerpt]]


def parse_markers(answer: str) -> list[int]:
    """提取回答中的引用编号，去重并按出现顺序返回。"""
    seen: list[int] = []
    for match in _MARKER.finditer(answer):
        number = int(match.group(1))
        if number not in seen:
            seen.append(number)
    return seen


def quote_hash_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def validate_citations(
    evidence: list[Evidence],
    markers: list[int],
    fetch_excerpt: FetchExcerpt,
) -> list[CitationView]:
    """逐条复核引用；读取失败、正文为空或版本失效的条目直接剔除。"""
    citations: list[CitationView] = []
    for number in markers:
        if not 1 <= number <= len(evidence):
            continue
        item = evidence[number - 1]
        try:
            excerpt = await fetch_excerpt(item.ref)
        except Exception:  # noqa: BLE001 - 任一条失效只剔除该条
            continue
        text = excerpt.text or ""
        if not text:
            continue
        citations.append(
            CitationView(
                ref=item.ref,
                locator=excerpt.locator or item.locator,
                title=excerpt.title or item.title,
                rank=number,
                quote_hash=quote_hash_of(text),
            )
        )
    return citations
