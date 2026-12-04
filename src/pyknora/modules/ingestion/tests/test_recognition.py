"""识别降级单测：阈值、图片嗅探、OCR → 多模态降级、阶段上报与 .doc 拦截。"""

from __future__ import annotations

import io
import uuid

import pytest
from PIL import Image

from pyknora.contracts.enums import ActorType, IngestStage, RecognitionSource, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import RecognitionUnavailable
from pyknora.modules.ingestion.parsing import (
    FileParser,
    ParseError,
    detect_format,
    valid_char_count,
)


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (24, 16), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _scanned_pdf() -> bytes:
    """Pillow 写出的图片 PDF：没有文字层，等价于扫描件。"""
    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, format="PDF")
    return buffer.getvalue()


class _FakeOcr:
    def __init__(self, text: str | None = None, error: Exception | None = None) -> None:
        self.text = text
        self.error = error

    async def recognize(self, ctx, image):
        del ctx, image
        if self.error is not None:
            raise self.error
        assert self.text is not None
        return self.text


class _FakeVision:
    def __init__(self, text: str) -> None:
        self.text = text

    async def recognize(self, ctx, image):
        del ctx, image
        return self.text


def test_valid_char_count_ignores_punctuation_and_space() -> None:
    assert valid_char_count("住宿费 500 元，上限！") == 9
    assert valid_char_count(" \n\t，。！") == 0


def test_detect_image_and_legacy_doc() -> None:
    assert detect_format(_png()) == "image"
    with pytest.raises(ParseError, match="另存为 .docx"):
        detect_format(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"legacy")


async def test_image_uses_ocr_when_result_is_long_enough() -> None:
    stages: list[IngestStage] = []

    async def report(stage: IngestStage) -> None:
        stages.append(stage)

    parser = FileParser(
        ocr=_FakeOcr("扫描件正文：住宿费上限六百元，餐补每日一百元。"),
        min_valid_chars=20,
    )
    parsed = await parser.parse(_ctx(), _png(), SourceType.FILE, report=report)

    assert "住宿费上限" in parsed.text
    assert parsed.pages[0].recognition is RecognitionSource.OCR
    assert stages == [IngestStage.OCR, IngestStage.OCR_REVIEW]


async def test_short_ocr_result_falls_back_to_vision() -> None:
    stages: list[IngestStage] = []

    async def report(stage: IngestStage) -> None:
        stages.append(stage)

    parser = FileParser(
        ocr=_FakeOcr("看不清"),
        vision=_FakeVision("多模态解析：住宿费上限六百元，餐补每日一百元。"),
        min_valid_chars=20,
    )
    parsed = await parser.parse(_ctx(), _png(), SourceType.FILE, report=report)

    assert "多模态解析" in parsed.text
    assert parsed.pages[0].recognition is RecognitionSource.VISION
    assert stages == [
        IngestStage.OCR,
        IngestStage.OCR_REVIEW,
        IngestStage.VISION,
        IngestStage.VISION_REVIEW,
    ]


async def test_unconfigured_ocr_falls_back_to_vision_directly() -> None:
    parser = FileParser(
        ocr=_FakeOcr(error=RecognitionUnavailable("未配置 OCR")),
        vision=_FakeVision("多模态解析：扫描件正文内容足够长。"),
        min_valid_chars=5,
    )
    parsed = await parser.parse(_ctx(), _png(), SourceType.FILE)
    assert parsed.pages[0].recognition is RecognitionSource.VISION


async def test_no_recognition_configured_fails_with_config_hint() -> None:
    parser = FileParser()
    with pytest.raises(ParseError, match="需要 OCR 或多模态模型"):
        await parser.parse(_ctx(), _png(), SourceType.FILE)


async def test_scanned_pdf_page_is_recognized_and_keeps_page_anchor() -> None:
    parser = FileParser(
        ocr=_FakeOcr("扫描页正文：差旅住宿报销标准与费用上限说明。"),
        min_valid_chars=20,
    )
    parsed = await parser.parse(_ctx(), _scanned_pdf(), SourceType.FILE)

    assert len(parsed.pages) == 1
    assert parsed.pages[0].page_no == 1
    assert parsed.pages[0].recognition is RecognitionSource.OCR
    assert parsed.pages[0].char_start == 0
