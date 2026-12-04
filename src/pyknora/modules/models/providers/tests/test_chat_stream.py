"""ChatProvider.astream_answer 的 mock 链路与取消检查。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from pyknora.modules.models.providers.chat import ChatProvider


class Cancel:
    def __init__(self, cancelled: bool = False) -> None:
        self.value = cancelled

    def is_cancelled(self) -> bool:
        return self.value

    async def wait(self) -> None:
        return None


class ChatStreamTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        runtime = SimpleNamespace(provider="mock", model_name="mock-chat")

        async def get_runtime(workspace_id, kind, plan):
            del workspace_id, kind, plan
            return runtime

        self.provider = ChatProvider(get_runtime)
        self.ctx = SimpleNamespace(workspace_id=uuid.uuid4())

    async def test_mock_streams_pieces(self) -> None:
        pieces = [
            piece
            async for piece in self.provider.astream_answer(
                self.ctx,
                system_prompt="system",
                user_prompt="用户问题：发薪日？",
                cancel=Cancel(),
            )
        ]
        answer = "".join(pieces)
        self.assertTrue(answer.startswith("[Mock Chat · mock-chat]"))
        self.assertIn("发薪日", answer)
        self.assertEqual(len(pieces) > 1, True)

    async def test_cancel_stops_before_first_piece(self) -> None:
        pieces = [
            piece
            async for piece in self.provider.astream_answer(
                self.ctx,
                system_prompt="system",
                user_prompt="用户问题：发薪日？",
                cancel=Cancel(cancelled=True),
            )
        ]
        self.assertEqual(pieces, [])
