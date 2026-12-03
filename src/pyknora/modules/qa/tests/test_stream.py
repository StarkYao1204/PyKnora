"""SSE 事件顺序、拒答、取消与终态唯一性。"""

from __future__ import annotations

import uuid
from unittest import IsolatedAsyncioTestCase

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.retrieval import Evidence
from pyknora.modules.qa.cancellation import registry
from pyknora.modules.qa.events import (
    CITATIONS,
    DELTA,
    DONE,
    ERROR,
    META,
    TERMINAL_EVENTS,
    encode_sse,
)
from pyknora.modules.qa.service import stream_events


def evidence() -> Evidence:
    ref = SourceRef(
        workspace_id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )
    return Evidence(
        ref=ref,
        text="员工每月 15 日发薪。",
        locator=SourceLocator(kind="SECTION", section_path=["员工手册"]),
        title="员工手册",
        score=0.9,
        rank=1,
    )


class StreamEventTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.run_id = uuid.uuid4()
        self.conversation_id = uuid.uuid4()
        self.cancel = registry.create(self.run_id)
        self.persisted: list[tuple[str, str, list]] = []

    def tearDown(self) -> None:
        registry.discard(self.run_id)

    async def persist(self, status: str, content: str, citations: list) -> None:
        self.persisted.append((status, content, citations))

    async def chat_stream(self, prompt: str):
        self.assertIn("授权参考证据", prompt)
        yield "你"
        yield "好"

    async def test_event_order_and_single_terminal(self) -> None:
        events = [
            event
            async for event in stream_events(
                run_id=self.run_id,
                conversation_id=self.conversation_id,
                query="发薪日？",
                evidence=[evidence()],
                history=[("用户", "上一问")],
                chat_stream=self.chat_stream,
                cancel=self.cancel,
                persist=self.persist,
            )
        ]
        types = [name for name, _ in events]
        self.assertEqual(types[:2], [META, CITATIONS])
        self.assertEqual(types[2:-1], [DELTA, DELTA])
        self.assertEqual(types[-1], DONE)
        self.assertEqual(sum(1 for name in types if name in TERMINAL_EVENTS), 1)
        self.assertEqual(events[0][1]["run_id"], str(self.run_id))
        self.assertEqual(len(events[1][1]["items"]), 1)
        self.assertEqual("".join(data["text"] for name, data in events if name == DELTA), "你好")
        self.assertEqual(self.persisted[-1][0], "COMPLETED")

    async def test_no_evidence_abstains(self) -> None:
        events = [
            event
            async for event in stream_events(
                run_id=self.run_id,
                conversation_id=self.conversation_id,
                query="发薪日？",
                evidence=[],
                history=[],
                chat_stream=self.chat_stream,
                cancel=self.cancel,
                persist=self.persist,
            )
        ]
        types = [name for name, _ in events]
        self.assertEqual(types, [META, CITATIONS, DELTA, DONE])
        self.assertEqual(events[-1][1]["status"], "abstained")
        self.assertEqual(self.persisted[-1][0], "ABSTAINED")

    async def test_cancel_stops_generation(self) -> None:
        registry.cancel(self.run_id)

        async def slow_stream(prompt: str):
            yield "不该出现"
            yield "也不该出现"

        events = [
            event
            async for event in stream_events(
                run_id=self.run_id,
                conversation_id=self.conversation_id,
                query="发薪日？",
                evidence=[evidence()],
                history=[],
                chat_stream=slow_stream,
                cancel=self.cancel,
                persist=self.persist,
            )
        ]
        self.assertEqual(events[-1][1]["status"], "cancelled")
        self.assertFalse(any(name == DELTA for name, _ in events))
        self.assertEqual(self.persisted[-1][0], "CANCELLED")

    async def test_downstream_error_emits_error_terminal(self) -> None:
        async def broken(prompt: str):
            raise RuntimeError("模型服务不可用")
            yield ""

        events = [
            event
            async for event in stream_events(
                run_id=self.run_id,
                conversation_id=self.conversation_id,
                query="发薪日？",
                evidence=[evidence()],
                history=[],
                chat_stream=broken,
                cancel=self.cancel,
                persist=self.persist,
            )
        ]
        self.assertEqual(events[-1][0], ERROR)
        self.assertEqual(events[-1][1]["error"]["code"], "DEPENDENCY_UNAVAILABLE")
        self.assertEqual(self.persisted[-1][0], "FAILED")

    def test_sse_frame_format(self) -> None:
        self.assertEqual(
            encode_sse(DELTA, {"text": "你好"}, 2),
            'id: 2\nevent: delta\ndata: {"text": "你好"}\n\n',
        )
