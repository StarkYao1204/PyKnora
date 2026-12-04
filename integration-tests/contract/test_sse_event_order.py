"""SSE 事件契约：事件名、顺序、citations 脱敏与终态唯一（V-S4.3 / V-S4.11）。

用真实 ``stream_events`` 驱动，验证：
meta → delta… → citations → done，且 citations 只含定位与 quote_hash，不含正文。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from pyknora.contracts.enums import AnswerKind
from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.retrieval import CitationView, Evidence
from pyknora.modules.qa.citations import quote_hash_of
from pyknora.modules.qa.events import CITATIONS, DELTA, DONE, ERROR, META
from pyknora.modules.qa.service import stream_events


def _evidence() -> Evidence:
    return Evidence(
        ref=SourceRef(
            workspace_id=uuid.uuid4(),
            kb_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            version_id=uuid.uuid4(),
            chunk_id=uuid.uuid4(),
        ),
        text="员工每月 15 日发薪。",
        locator=SourceLocator(kind="SECTION", section_path=["员工手册"]),
        title="员工手册",
        score=0.9,
        rank=1,
    )


async def test_sse_contract_order_and_redacted_citations() -> None:
    run_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    item = _evidence()
    persisted: list[tuple[str, str, list, str]] = []
    cancelled = False

    async def chat_stream(prompt: str):
        assert "授权参考证据" in prompt
        yield "根据"
        yield "证据 [1]"

    async def validate(answer: str):
        assert "[1]" in answer
        return [
            CitationView(
                ref=item.ref,
                locator=item.locator,
                title=item.title,
                rank=1,
                quote_hash=quote_hash_of(item.text),
            )
        ]

    async def persist(
        status: str,
        content: str,
        citations: list,
        answer_kind: str,
        refusal_code: str | None = None,
    ) -> None:
        persisted.append((status, content, citations, answer_kind))

    events = [
        event
        async for event in stream_events(
            run_id=run_id,
            conversation_id=conversation_id,
            query="发薪日？",
            evidence=[item],
            history=[],
            chat_stream=chat_stream,
            cancel=type("C", (), {"is_cancelled": lambda self: cancelled})(),
            persist=persist,
            validate=validate,
            deadline_at=datetime.now(UTC) + timedelta(seconds=30),
            max_output_tokens=2048,
        )
    ]

    names = [name for name, _ in events]
    assert names[0] == META
    assert names[-2] == CITATIONS
    assert names[-1] == DONE
    assert set(names[1:-2]) <= {DELTA}
    assert sum(1 for name in names if name in {DONE, ERROR}) == 1

    citations = events[-2][1]["items"]
    assert len(citations) == 1
    assert set(citations[0]) == {"ref", "locator", "title", "rank", "quote_hash"}
    assert "text" not in citations[0]
    assert len(citations[0]["quote_hash"]) == 64

    done = events[-1][1]
    assert done["status"] == "COMPLETED"
    assert done["answer_kind"] == AnswerKind.ANSWER.value
    assert persisted and persisted[-1][0] == "COMPLETED"
    assert persisted[-1][3] == AnswerKind.ANSWER.value
    assert all("text" not in citation for citation in persisted[-1][2])
