"""TXT / MD 解析的边界测试：空文件、超限、编码、行数、标题层级。"""

from pathlib import Path
from uuid import uuid4

import pytest

from pyknora.contracts.enums import ActorType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.modules.ingestion.parsing import MAX_FILE_BYTES, ParseError, TextParser, headings_of

FIXTURES = Path(__file__).resolve().parents[5] / "test-fixtures" / "documents"


@pytest.fixture
def ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid4(),
        workspace_id=uuid4(),
    )


@pytest.mark.asyncio
async def test_parse_txt_counts_lines(ctx: AuthContext) -> None:
    raw = (FIXTURES / "reimbursement_policy_v1.txt").read_bytes()
    parsed = await TextParser().parse(ctx, raw, SourceType.FILE)
    assert parsed.source_type is SourceType.FILE
    assert parsed.line_count == len(raw.decode("utf-8").splitlines())
    assert "住宿费" in parsed.text


@pytest.mark.asyncio
async def test_parse_md_keeps_full_text(ctx: AuthContext) -> None:
    raw = (FIXTURES / "tech_manual_v1.md").read_bytes()
    parsed = await TextParser().parse(ctx, raw, SourceType.FILE)
    assert parsed.line_count == len(raw.decode("utf-8").splitlines())
    assert "## 1. 增量发布规则" in parsed.text


@pytest.mark.asyncio
async def test_parse_empty_file_rejected(ctx: AuthContext) -> None:
    with pytest.raises(ParseError, match="空文件"):
        await TextParser().parse(ctx, b"", SourceType.FILE)


@pytest.mark.asyncio
async def test_parse_over_limit_rejected(ctx: AuthContext) -> None:
    with pytest.raises(ParseError, match="超过"):
        await TextParser().parse(ctx, b"x" * (MAX_FILE_BYTES + 1), SourceType.FILE)


@pytest.mark.asyncio
async def test_parse_invalid_utf8_rejected(ctx: AuthContext) -> None:
    raw = (FIXTURES / "invalid_utf8.txt").read_bytes()
    with pytest.raises(ParseError, match="UTF-8"):
        await TextParser().parse(ctx, raw, SourceType.FILE)


@pytest.mark.asyncio
async def test_parse_url_source_rejected(ctx: AuthContext) -> None:
    with pytest.raises(ParseError, match="不支持"):
        await TextParser().parse(ctx, b"http://x", SourceType.URL)


def test_headings_of_extracts_levels() -> None:
    text = "# 标题一\n正文\n## 小节\n内容\n### 更细\n末行"
    assert headings_of(text) == [(1, 1, "标题一"), (3, 2, "小节"), (5, 3, "更细")]
