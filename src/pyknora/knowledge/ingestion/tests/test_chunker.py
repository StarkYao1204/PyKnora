"""S-B4 切片器单元测试（不依赖 pytest，可直接运行）。

核心验收点：确定性 —— 同一版本、相同输入，重试任意次，chunk_ordinal 与 chunk_id
完全一致，且 chunk_id 不含随机成分。覆盖：
- 切片数稳定、重试结果逐字段一致；
- chunk_id = version_id + ordinal 确定性拼接（不用 uuid）；
- chunk_ordinal 从 1 递增、稳定键 (version_id, ordinal) 唯一；
- TXT 每 20 行 + 空行分段；MD 空行分段；
- 空内容返回空列表；
- 行号锚点正确（line_start/line_end）。
"""

from __future__ import annotations

from pyknora.knowledge.ingestion.chunker import ChunkRequest, chunk_text
from pyknora.knowledge.ingestion.parsers.detect import TextKind


def _req(content: str, kind: TextKind = TextKind.TXT, version_id: str = "v1") -> ChunkRequest:
    return ChunkRequest(
        workspace_id="w1",
        kb_id="k1",
        document_id="d1",
        version_id=version_id,
        content=content,
        kind=kind,
    )


def test_chunk_id_is_deterministic_no_uuid():
    content = "line1\nline2\nline3"
    a = chunk_text(_req(content))
    b = chunk_text(_req(content))
    assert len(a) == len(b) == 1
    assert a[0].chunk_id == b[0].chunk_id == "chunk-v1-1"
    assert a[0].chunk_ordinal == b[0].chunk_ordinal == 1


def test_retry_many_times_identical():
    content = "\n".join(f"line{i}" for i in range(1, 51))  # 50 行，应分多块
    first = chunk_text(_req(content))
    for _ in range(20):
        again = chunk_text(_req(content))
        assert [(c.chunk_id, c.chunk_ordinal, c.text, c.locator) for c in again] == [
            (c.chunk_id, c.chunk_ordinal, c.text, c.locator) for c in first
        ]


def test_ordinal_increments_and_stable_key_unique():
    content = "\n".join(f"line{i}" for i in range(1, 61))  # 60 行 -> 3 块
    chunks = chunk_text(_req(content))
    ordinals = [c.chunk_ordinal for c in chunks]
    assert ordinals == [1, 2, 3]
    # 稳定键 (version_id, chunk_ordinal) 唯一
    keys = [(c.version_id, c.chunk_ordinal) for c in chunks]
    assert len(keys) == len(set(keys))
    # chunk_id 确定性拼接
    assert [c.chunk_id for c in chunks] == ["chunk-v1-1", "chunk-v1-2", "chunk-v1-3"]


def test_txt_20_lines_per_block():
    content = "\n".join(f"line{i}" for i in range(1, 41))  # 40 行 -> 2 块
    chunks = chunk_text(_req(content))
    assert len(chunks) == 2
    assert chunks[0].locator.line_start == 1
    assert chunks[0].locator.line_end == 20
    assert chunks[1].locator.line_start == 21
    assert chunks[1].locator.line_end == 40


def test_txt_blank_line_split():
    content = "para1 line1\npara1 line2\n\npara2 line1"
    chunks = chunk_text(_req(content))
    assert len(chunks) == 2
    assert chunks[0].text == "para1 line1\npara1 line2"
    assert chunks[1].text == "para2 line1"


def test_md_split_by_blank_line():
    content = "# title\n\nbody line1\nbody line2\n\nfooter"
    chunks = chunk_text(_req(content, kind=TextKind.MD))
    assert len(chunks) == 3
    assert chunks[0].text == "# title"
    assert chunks[1].text == "body line1\nbody line2"
    assert chunks[2].text == "footer"


def test_empty_content_returns_empty():
    assert chunk_text(_req("")) == []


def test_locator_kind_is_text_lines():
    chunks = chunk_text(_req("a\nb\nc"))
    assert chunks[0].locator.kind == "TEXT_LINES"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")
