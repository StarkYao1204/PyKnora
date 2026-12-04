"""多模态（Vision）识别适配：OpenAI 兼容的图片输入，mock 走确定性文本。

OCR 已改为本地 RapidOCR（见 ``modules/ingestion/ocr.py``）；本模块只负责
「OCR 结果不足或不可用」之后的最后一档多模态解析。运行凭据由
``ModelConfigPort`` 注入（库里的生效配置或环境变量兜底）；未配置时抛
``RecognitionUnavailable``，由解析链决定是否给出「请配置识别模型」的失败提示。
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from uuid import UUID

import httpx

from pyknora.contracts.enums import ModelType
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.ingestion import RecognitionUnavailable
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelRuntime

_PROMPT = "解析这张图片的版面与文字，输出可检索的正文；只输出正文，不要解释。"

# 离线替身的确定性输出：长度足够通过默认阈值（20）。
_MOCK_TEXT = "多模态解析正文：本页为扫描件，差旅住宿上限为六百元，餐补每日一百元。"

RuntimeGetter = Callable[[UUID, ModelType, EmbeddingMigrationPlan | None], Awaitable[ModelRuntime]]


class VisionProvider:
    def __init__(self, get_runtime: RuntimeGetter) -> None:
        self._get_runtime = get_runtime

    async def recognize(self, ctx: object, image: bytes) -> str:
        try:
            runtime = await self._get_runtime(ctx.workspace_id, ModelType.VISION, None)  # type: ignore[attr-defined]
        except DomainError as exc:
            if exc.code == ErrorCode.NOT_FOUND.value:
                raise RecognitionUnavailable("未配置多模态（VISION）模型") from exc
            raise
        provider = runtime.provider.strip().casefold()
        if provider == "mock":
            return _MOCK_TEXT
        if provider in {"openai_compatible", "openai", "deepseek"}:
            return await _recognize_openai(runtime, image)
        raise ValueError(f"多模态适配器不支持 provider：{runtime.provider}")


def _image_mime(image: bytes) -> str:
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image.startswith(b"BM"):
        return "image/bmp"
    if image.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if image.startswith(b"RIFF") and image[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


async def _recognize_openai(runtime: ModelRuntime, image: bytes) -> str:
    endpoint = runtime.endpoint.rstrip("/")
    if not endpoint or endpoint.startswith("env://"):
        raise ValueError("多模态模型未配置有效的 endpoint")
    url = endpoint if endpoint.endswith("/chat/completions") else f"{endpoint}/chat/completions"
    api_key = runtime.api_key.get_secret_value()
    headers = {"Content-Type": "application/json"}
    if api_key and api_key != "env-placeholder":
        headers["Authorization"] = f"Bearer {api_key}"
    encoded = base64.b64encode(image).decode("ascii")
    body = {
        "model": runtime.model_name,
        "temperature": 0,
        "max_tokens": 2048,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{_image_mime(image)};base64,{encoded}"},
                    },
                ],
            }
        ],
    }
    timeout_s = max(1.0, runtime.timeout_ms / 1000)
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        response = await client.post(url, json=body, headers=headers)
        response.raise_for_status()
        payload = response.json()
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("多模态模型返回结构不合法") from exc
    if not isinstance(content, str) or not content.strip():
        raise ValueError("多模态模型返回空文本")
    return content.strip()


__all__ = ["VisionProvider"]
