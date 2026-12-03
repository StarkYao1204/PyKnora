"""Rerank 模型适配：兼容 Cohere / Jina / bge 一类的 ``/rerank`` 接口与离线 mock。

与 Embedding 适配同构：运行凭据统一来自 ``ModelConfigPort.get_runtime``，
优先取工作区在库中生效的 RERANK 配置，缺失时回落到 ``.env`` 的 ``RERANK_*``。
未配置时返回 ``None``，由检索层判定为 ``NOT_CONFIGURED`` 并降级。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from hashlib import shake_256
from typing import Any
from uuid import UUID

import httpx

from pyknora.contracts.enums import ModelType
from pyknora.contracts.errors import DomainError
from pyknora.contracts.models import ModelRuntime

# 百炼（DashScope）走 OpenAI 兼容接口，路径是复数 /reranks
_DASHSCOPE_PROVIDERS = frozenset({"dashscope", "bailian", "aliyun"})
_OPENAI_COMPATIBLE_PROVIDERS = frozenset({"openai_compatible", "openai", "cohere", "jina"})
_RERANK_PROVIDERS = _DASHSCOPE_PROVIDERS | _OPENAI_COMPATIBLE_PROVIDERS


class RerankProvider:
    """把 (工作区, 问题, 候选文本) 转成逐条相关度分数。"""

    def __init__(
        self,
        get_runtime: Callable[[UUID, ModelType, Any], Awaitable[ModelRuntime]],
    ) -> None:
        self._get_runtime = get_runtime

    async def __call__(
        self, workspace_id: UUID, query: str, documents: Sequence[str]
    ) -> list[float] | None:
        try:
            runtime = await self._get_runtime(workspace_id, ModelType.RERANK, None)
        except DomainError as exc:
            if exc.code == "NOT_FOUND":
                return None
            raise
        if runtime.workspace_id != workspace_id or runtime.model_type != ModelType.RERANK:
            raise ValueError("Rerank 配置与当前工作区或模型用途不一致")

        provider = runtime.provider.casefold()
        if provider == "mock":
            return [_mock_score(query, document) for document in documents]
        if provider in _RERANK_PROVIDERS:
            endpoint = str(runtime.endpoint or "")
            if not endpoint or endpoint.startswith("env://"):
                # 配了 provider 却没填地址，等同于没配；降级比报错更符合检索的可用性要求
                return None
            path = "/reranks" if provider in _DASHSCOPE_PROVIDERS else "/rerank"
            return await _rerank_http(runtime, query, documents, path=path)

        raise ValueError(f"当前适配器不支持 Rerank provider: {runtime.provider}")


async def _rerank_http(
    runtime: ModelRuntime, query: str, documents: Sequence[str], *, path: str
) -> list[float]:
    url = _rerank_url(str(runtime.endpoint or ""), path)
    api_key = (
        runtime.api_key.get_secret_value() if hasattr(runtime.api_key, "get_secret_value") else ""
    )
    timeout_s = max(1.0, float(runtime.timeout_ms) / 1000.0)
    headers = {"Content-Type": "application/json"}
    if api_key and api_key != "env-placeholder":
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        response = await client.post(
            url,
            json={
                "model": runtime.model_name,
                "query": query,
                "documents": list(documents),
                "top_n": len(documents),
            },
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()

    return _parse_scores(payload, len(documents))


def _rerank_url(endpoint: str, path: str) -> str:
    """补全 rerank 端点；已含完整路径时原样使用。

    百炼的 OpenAI 兼容接口是复数 ``/reranks``，vLLM/TEI/Jina 一类是 ``/rerank``，
    因此调用方按 provider 传入 ``path``。
    """
    base = endpoint.rstrip("/")
    if not base or base.startswith("env://"):
        raise ValueError("Rerank 必须配置有效的 RERANK_BASE_URL / endpoint")
    if "/services/rerank/" in base:
        raise ValueError("DashScope 原生 rerank 端点不支持，请改用 /compatible-api/v1 兼容接口")
    return base if base.endswith(("/rerank", "/reranks")) else f"{base}{path}"


def _parse_scores(payload: object, size: int) -> list[float]:
    """兼容 ``results`` / ``data`` / ``output.results`` 三种包裹，缺项按 0 分补齐。"""
    items: object = None
    if isinstance(payload, dict):
        items = payload.get("results") or payload.get("data") or payload.get("rerank_results")
        if items is None and isinstance(payload.get("output"), dict):
            items = payload["output"].get("results")
    elif isinstance(payload, list):
        items = payload
    if not isinstance(items, list):
        raise ValueError("Rerank 接口返回结构不符合预期")

    scores = [0.0] * size
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError("Rerank 返回项必须是对象")
        index = item.get("index", position)
        value = item.get("relevance_score", item.get("score"))
        if not isinstance(index, int) or isinstance(index, bool):
            raise ValueError("Rerank 返回项缺少合法的 index")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("Rerank 返回项缺少合法的分数")
        if 0 <= index < size:
            scores[index] = float(value)
    return scores


def _mock_score(query: str, document: str) -> float:
    """离线确定性分数：词面重叠为主，哈希扰动打破并列。"""
    terms = {term for term in query.casefold().split() if term}
    text = document.casefold()
    overlap = sum(1 for term in terms if term in text) / len(terms) if terms else 0.0
    jitter = int.from_bytes(shake_256(f"{query}\x00{document}".encode()).digest(2), "big") / 65535.0
    return round(min(1.0, 0.6 * overlap + 0.4 * jitter), 6)
