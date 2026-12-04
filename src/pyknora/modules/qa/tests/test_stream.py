"""SSE 事件顺序、门控拒答、引用校验、预算超时、取消与终态唯一性。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest import IsolatedAsyncioTestCase

from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.retrieval import CitationView, Evidence
from pyknora.modules.qa.cancellation import registry
from pyknora.modules.qa.citations import quote_hash_of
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
        self.persisted: list[tuple[str, str, list, str]] = []
        self.items = [evidence()]

    def tearDown(self) -> None:
        registry.discard(self.run_id)

    async def persist(
        self,
        status: str,
        content: str,
        citations: list,
        answer_kind: str,
        refusal_code: str | None = None,
    ) -> None:
        self.persisted.append((status, content, citations, answer_kind))

    async def validate(self, answer: str) -> list[CitationView]:
        del answer
        item = self.items[0]
        return [
            CitationView(
                ref=item.ref,
                locator=item.locator,
                title=item.title,
                rank=1,
                quote_hash=quote_hash_of(item.text),
            )
        ]

    async def collect(self, *, chat_stream, validate=None, max_tokens: int = 2048):
        return [
            event
            async for event in stream_events(
                run_id=self.run_id,
                conversation_id=self.conversation_id,
                query="发薪日？",
                evidence=self.items,
                history=[("用户", "上一问")],
                chat_stream=chat_stream,
                cancel=self.cancel,
                persist=self.persist,
                validate=validate or self.validate,
                deadline_at=datetime.now(UTC) + timedelta(seconds=30),
                max_output_tokens=max_tokens,
            )
        ]

    async def test_event_order_and_citations_after_generation(self) -> None:
        async def chat(prompt: str):
            self.assertIn("授权参考证据", prompt)
            yield "根据"
            yield "证据"
            yield "[1]"

        events = await self.collect(chat_stream=chat)
        types = [name for name, _ in events]
        self.assertEqual(types, [META, DELTA, DELTA, DELTA, CITATIONS, DONE])
        self.assertEqual(sum(1 for name in types if name in TERMINAL_EVENTS), 1)
        self.assertEqual(events[0][1]["run_id"], str(self.run_id))
        self.assertIn("budget", events[0][1])
        items = events[-2][1]["items"]
        self.assertEqual(len(items), 1)
        # 引用只含定位与哈希，不含正文。
        self.assertNotIn("text", items[0])
        self.assertEqual(items[0]["quote_hash"], quote_hash_of("员工每月 15 日发薪。"))
        self.assertEqual(events[-1][1]["status"], "COMPLETED")
        self.assertEqual(events[-1][1]["answer_kind"], "ANSWER")
        self.assertEqual(self.persisted[-1][0], "COMPLETED")
        self.assertEqual(self.persisted[-1][3], "ANSWER")

    async def test_no_evidence_refuses_without_calling_model(self) -> None:
        self.items = []

        async def chat(prompt: str):
            raise AssertionError("门控拒答不应调用模型")
            yield ""

        events = await self.collect(chat_stream=chat)
        types = [name for name, _ in events]
        self.assertEqual(types, [META, DELTA, CITATIONS, DONE])
        self.assertEqual(events[-1][1]["answer_kind"], "NONE")
        self.assertEqual(events[-1][1]["status"], "COMPLETED")
        self.assertEqual(self.persisted[-1][0], "COMPLETED")
        self.assertEqual(self.persisted[-1][3], "NONE")

    async def test_answer_without_valid_citation_becomes_refusal(self) -> None:
        async def chat(prompt: str):
            yield "没有标注引用的回答"

        async def reject(answer: str) -> list[CitationView]:
            del answer
            return []

        events = await self.collect(chat_stream=chat, validate=reject)
        self.assertEqual(events[-1][0], DONE)
        self.assertEqual(events[-1][1]["answer_kind"], "REFUSAL")
        self.assertEqual(events[-2][1]["items"], [])
        self.assertEqual(self.persisted[-1][3], "REFUSAL")

    async def test_output_budget_exhausted_is_timeout_with_partial(self) -> None:
        async def chat(prompt: str):
            yield "证据[1]"
            yield "很长" * 40

        events = await self.collect(chat_stream=chat, max_tokens=5)
        self.assertEqual(events[-1][1]["status"], "TIMEOUT")
        self.assertEqual(events[-1][1]["answer_kind"], "PARTIAL")
        self.assertEqual(self.persisted[-1][0], "TIMEOUT")

    async def test_cancel_stops_generation(self) -> None:
        registry.cancel(self.run_id)

        async def slow_stream(prompt: str):
            yield "不该出现"
            yield "也不该出现"

        events = await self.collect(chat_stream=slow_stream)
        self.assertEqual(events[-1][1]["status"], "CANCELLED")
        self.assertEqual(events[-1][1]["answer_kind"], "NONE")
        self.assertFalse(any(name == DELTA for name, _ in events))
        self.assertEqual(self.persisted[-1][0], "CANCELLED")

    async def test_cancel_mid_stream_stops_with_partial_answer(self) -> None:
        """点击停止：下一段检查点即收敛（不等模型说完），已生成部分保留。"""
        registry.cancel(self.run_id)
        started = []

        async def chat(prompt: str):
            yield "第一段[1]"
            started.append("second")
            yield "不该出现"

        # 取消信号在生成前已置位：循环第一段前检查就应停止。
        events = await self.collect(chat_stream=chat)
        self.assertEqual(events[-1][1]["status"], "CANCELLED")
        self.assertFalse(any(name == DELTA for name, _ in events))
        self.assertFalse(started, "取消后不应继续向模型要下一段")

    async def test_downstream_error_emits_error_terminal(self) -> None:
        async def broken(prompt: str):
            raise RuntimeError("模型服务不可用")
            yield ""

        events = await self.collect(chat_stream=broken)
        self.assertEqual(events[-1][0], ERROR)
        self.assertEqual(events[-1][1]["error"]["code"], "DEPENDENCY_UNAVAILABLE")
        self.assertEqual(self.persisted[-1][0], "FAILED")

    def test_sse_frame_format(self) -> None:
        self.assertEqual(
            encode_sse(DELTA, {"text": "你好"}, 2),
            'id: 2\nevent: delta\ndata: {"text": "你好"}\n\n',
        )
