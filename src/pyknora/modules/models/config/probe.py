"""Minimal HTTP checks for the supported model gateways."""

from __future__ import annotations

import json
from asyncio import timeout
from datetime import UTC, datetime
from math import isfinite
from time import perf_counter

import httpx

from pyknora.contracts.enums import ModelType
from pyknora.contracts.errors import ErrorCode, FailureView
from pyknora.contracts.models import ModelRuntime, ProbeResult

_OPENAI_COMPATIBLE = {"openai", "openai_compatible"}
_DASHSCOPE = {"dashscope", "bailian", "aliyun"}
_CHAT = _OPENAI_COMPATIBLE | {"deepseek"}
_RERANK = _OPENAI_COMPATIBLE | _DASHSCOPE | {"cohere", "jina"}
_MAX_RESPONSE_BYTES = 1024 * 1024


def _request(runtime: ModelRuntime) -> tuple[httpx.URL, dict]:
    provider = runtime.provider.strip().casefold()
    model = runtime.model_name
    if runtime.model_type == ModelType.EMBEDDING and provider in _OPENAI_COMPATIBLE:
        suffix, body = "/embeddings", {"model": model, "input": ["probe"]}
        compatible_paths = (suffix,)
    elif runtime.model_type in (ModelType.CHAT, ModelType.VISION) and (provider in _CHAT):
        suffix = "/chat/completions"
        compatible_paths = (suffix,)
        body = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply OK."}],
            "max_tokens": 1,
            "stream": False,
        }
    elif runtime.model_type == ModelType.RERANK and provider in _RERANK:
        suffix = "/reranks" if provider in _DASHSCOPE else "/rerank"
        compatible_paths = ("/rerank", "/reranks")
        body = {"model": model, "query": "probe", "documents": ["probe"], "top_n": 1}
    else:
        raise ValueError("Provider does not support this model type")

    url = httpx.URL(runtime.endpoint.strip())
    if url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.fragment:
        raise ValueError("Invalid model endpoint")
    path = url.path.rstrip("/")
    if runtime.model_type in (ModelType.CHAT, ModelType.VISION) and path.endswith(suffix):
        raise ValueError("The chat provider requires a base URL")
    if runtime.model_type == ModelType.RERANK and "/services/rerank/" in path:
        raise ValueError("Use the DashScope compatible endpoint")
    if not path.endswith(compatible_paths):
        path += suffix
    return url.copy_with(path=path), body


def _is_number(value: object) -> bool:
    return type(value) in {float, int} and isfinite(value)


def _embedding_dimension(payload: dict) -> int:
    (item,) = payload["data"]
    vector = item["embedding"]
    if not isinstance(vector, list) or not vector or not all(map(_is_number, vector)):
        raise ValueError("Invalid embedding")
    return len(vector)


def _check_chat(payload: dict) -> None:
    message = payload["choices"][0]["message"]
    if message["role"] != "assistant" or "content" not in message:
        raise ValueError("Missing assistant response")


def _check_rerank(payload: dict | list) -> None:
    if isinstance(payload, list):
        items = payload
    else:
        items = payload.get("results") or payload.get("data") or payload.get("rerank_results")
        if items is None and isinstance(payload.get("output"), dict):
            items = payload["output"].get("results")
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("Invalid rerank results")
    (item,) = items
    index = item.get("index", 0)
    if (
        type(index) is not int
        or index != 0
        or not _is_number(item.get("relevance_score", item.get("score")))
    ):
        raise ValueError("Invalid rerank score")


class ModelProbe:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def __call__(self, runtime: ModelRuntime) -> ProbeResult:
        started = perf_counter()
        if runtime.provider.strip().casefold() == "mock":
            return self._result(
                started, dimension=768 if runtime.model_type == ModelType.EMBEDDING else None
            )
        try:
            endpoint, body = _request(runtime)
        except (httpx.InvalidURL, ValueError):
            return self._result(started, error=ErrorCode.INVALID_REQUEST)

        secret = runtime.api_key.get_secret_value()
        headers = (
            {"Authorization": f"Bearer {secret}"} if secret and secret != "env-placeholder" else {}
        )
        timeout_seconds = max(1.0, runtime.timeout_ms / 1000)
        try:
            async with (
                timeout(timeout_seconds),
                httpx.AsyncClient(
                    timeout=timeout_seconds, follow_redirects=False, transport=self._transport
                ) as client,
                client.stream("POST", endpoint, json=body, headers=headers) as response,
            ):
                response.raise_for_status()
                raw = bytearray()
                async for part in response.aiter_bytes():
                    if len(raw) + len(part) > _MAX_RESPONSE_BYTES:
                        raise ValueError("Response is too large")
                    raw.extend(part)
            payload = json.loads(raw)
            dimension = None
            if runtime.model_type == ModelType.EMBEDDING:
                dimension = _embedding_dimension(payload)
            elif runtime.model_type in (ModelType.CHAT, ModelType.VISION):
                _check_chat(payload)
            else:
                _check_rerank(payload)
        except (TimeoutError, httpx.TimeoutException):
            return self._result(started, error=ErrorCode.UPSTREAM_TIMEOUT, retryable=True)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429 or exc.response.status_code >= 500:
                return self._result(started, error=ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True)
            return self._result(started, error=ErrorCode.UPSTREAM_BAD_RESPONSE)
        except httpx.RequestError:
            return self._result(started, error=ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True)
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError):
            return self._result(started, error=ErrorCode.UPSTREAM_BAD_RESPONSE)
        return self._result(started, dimension=dimension)

    @staticmethod
    def _result(
        started: float,
        *,
        dimension: int | None = None,
        error: ErrorCode | None = None,
        retryable: bool = False,
    ) -> ProbeResult:
        messages = {
            ErrorCode.INVALID_REQUEST: "该模型提供方或端点配置不受支持。",
            ErrorCode.UPSTREAM_TIMEOUT: "模型服务探测超时。",
            ErrorCode.UPSTREAM_UNAVAILABLE: "模型服务暂不可用。",
            ErrorCode.UPSTREAM_BAD_RESPONSE: "模型服务拒绝请求或响应格式无效。",
        }
        return ProbeResult(
            ok=error is None,
            latency_ms=round((perf_counter() - started) * 1000),
            checked_at=datetime.now(UTC),
            embedding_dimension=dimension,
            failure=FailureView(code=error.value, message=messages[error], retryable=retryable)
            if error is not None
            else None,
        )
