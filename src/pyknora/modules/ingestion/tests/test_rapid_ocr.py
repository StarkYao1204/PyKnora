"""本地 RapidOCR 端口：文本拼接、置信度信号与离线替身。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from pyknora.contracts.enums import ActorType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import RecognitionUnavailable
from pyknora.modules.ingestion.ocr import RapidOcrPort


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


class _Engine:
    def __init__(self, txts, scores) -> None:
        self.txts = txts
        self.scores = scores
        self.calls = 0

    def __call__(self, image: bytes):
        self.calls += 1
        return SimpleNamespace(txts=self.txts, scores=self.scores)


async def test_joins_lines_and_returns_text() -> None:
    engine = _Engine(["第一行", "第二行"], [0.9, 0.8])
    port = RapidOcrPort(engine=engine)

    assert await port.recognize(_ctx(), b"image") == "第一行\n第二行"
    assert engine.calls == 1


async def test_low_average_confidence_returns_empty_for_fallback() -> None:
    port = RapidOcrPort(engine=_Engine(["模糊"], [0.2]), min_confidence=0.5)
    assert await port.recognize(_ctx(), b"image") == ""


async def test_confidence_gate_disabled_by_default() -> None:
    port = RapidOcrPort(engine=_Engine(["模糊"], [0.2]))
    assert await port.recognize(_ctx(), b"image") == "模糊"


async def test_empty_output_returns_empty_text() -> None:
    port = RapidOcrPort(engine=_Engine(None, None))
    assert await port.recognize(_ctx(), b"image") == ""


async def test_engine_failure_becomes_recognition_unavailable() -> None:
    class _Broken:
        def __call__(self, image: bytes):
            raise RuntimeError("模型文件损坏")

    port = RapidOcrPort(engine=_Broken())
    with pytest.raises(RecognitionUnavailable, match="模型文件损坏"):
        await port.recognize(_ctx(), b"image")


async def test_mock_backend_does_not_load_engine() -> None:
    port = RapidOcrPort(backend="mock")
    text = await port.recognize(_ctx(), b"image")
    assert "OCR识别正文" in text


async def test_disabled_backend_raises_unavailable() -> None:
    port = RapidOcrPort(backend="disabled")
    with pytest.raises(RecognitionUnavailable, match="已禁用"):
        await port.recognize(_ctx(), b"image")
