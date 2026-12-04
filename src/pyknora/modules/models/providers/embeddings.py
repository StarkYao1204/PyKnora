"""精简范围的 Embedding 适配，默认使用确定性的 Mock。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from hashlib import shake_256
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import UUID

import httpx

from pyknora.contracts.models import EmbeddingBatch, EmbeddingMigrationPlan

if TYPE_CHECKING:
    from pyknora.contracts.identity import AuthContext


class EmbeddingRuntime(Protocol):
    workspace_id: UUID
    model_config_id: UUID
    model_type: str
    provider: str
    embedding_dimension: int | None


class EmbeddingProvider:
    def __init__(
        self,
        get_runtime: Callable[
            [UUID, Literal["EMBEDDING"], EmbeddingMigrationPlan | None],
            Awaitable[EmbeddingRuntime],
        ],
    ) -> None:
        self._get_runtime = get_runtime

    async def embed_texts(
        self,
        ctx: AuthContext,
        texts: Sequence[str],
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> EmbeddingBatch:
        workspace_id = ctx.workspace_id
        if migration_plan is not None and migration_plan.workspace_id != workspace_id:
            raise ValueError("迁移计划不属于当前工作区")

        runtime = await self._get_runtime(workspace_id, "EMBEDDING", migration_plan)
        if runtime.workspace_id != workspace_id or runtime.model_type != "EMBEDDING":
            raise ValueError("Embedding 配置与当前工作区或模型用途不一致")
        if migration_plan is not None and runtime.model_config_id != migration_plan.to_config_id:
            raise ValueError("Embedding 配置与迁移计划目标不一致")
        provider = runtime.provider.casefold()
        if provider == "mock":
            dimension = runtime.embedding_dimension
            if dimension is None or dimension <= 0:
                raise ValueError("Embedding 配置缺少有效的探测维度")
            return EmbeddingBatch(
                model_config_id=runtime.model_config_id,
                dimension=dimension,
                vectors=[_mock_vector(runtime.model_config_id, text, dimension) for text in texts],
            )

        if provider in {"openai_compatible", "openai"}:
            return await _embed_openai_compatible(runtime, texts)

        raise ValueError(f"当前适配器不支持 Embedding provider: {runtime.provider}")


async def _embed_openai_compatible(runtime: Any, texts: Sequence[str]) -> EmbeddingBatch:
    """调用任意 OpenAI 兼容的 /embeddings 接口（支持 .env 或 DB 配置）。

    上游对单次请求的 input 数量与总字符数有上限（DashScope text-embedding-v4
    单批最多 10 条、总 token 约 8192），整篇文档一次发送会直接 400。
    这里同时按条数与字符预算分批，保持返回顺序与输入一致。
    """
    endpoint = str(getattr(runtime, "endpoint", "") or "").rstrip("/")
    if not endpoint or endpoint.startswith("env://"):
        raise ValueError("openai_compatible Embedding 必须配置有效的 EMBEDDING_BASE_URL / endpoint")
    url = endpoint if endpoint.endswith("/embeddings") else f"{endpoint}/embeddings"
    api_key_obj = getattr(runtime, "api_key", None)
    api_key = (
        api_key_obj.get_secret_value()
        if hasattr(api_key_obj, "get_secret_value")
        else str(api_key_obj or "")
    )
    timeout_s = max(1.0, float(getattr(runtime, "timeout_ms", 30_000)) / 1000.0)
    headers = {"Content-Type": "application/json"}
    if api_key and api_key != "env-placeholder":
        headers["Authorization"] = f"Bearer {api_key}"

    vectors: list[list[float]] = []
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for batch in _batches(texts):
            try:
                resp = await client.post(
                    url,
                    json={"model": getattr(runtime, "model_name", ""), "input": batch},
                    headers=headers,
                )
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                # 把上游错误体带出来，避免只看到“400 Bad Request”无法定位。
                detail = exc.response.text[:500]
                raise ValueError(
                    f"Embedding 接口返回 {exc.response.status_code}：{detail}"
                ) from exc
            payload = resp.json()
            items = sorted(payload["data"], key=lambda item: item.get("index", 0))
            batch_vectors = [[float(v) for v in item["embedding"]] for item in items]
            if len(batch_vectors) != len(batch):
                raise ValueError("Embedding 接口返回数量与输入数量不一致")
            vectors.extend(batch_vectors)

    if not vectors:
        raise ValueError("Embedding 接口返回空向量列表")
    dimension = len(vectors[0])
    if any(len(vector) != dimension for vector in vectors):
        raise ValueError("Embedding 接口返回的向量维度不一致")
    return EmbeddingBatch(
        model_config_id=runtime.model_config_id,
        dimension=dimension,
        vectors=vectors,
    )


# 单批条数与字符预算：兼顾 DashScope 的 10 条 / 8192 token 限制与其他兼容服务。
_EMBED_BATCH_MAX_ITEMS = 10
_EMBED_BATCH_MAX_CHARS = 6_000


def _batches(texts: Sequence[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    chars = 0
    for text in texts:
        size = len(text)
        if current and (
            len(current) >= _EMBED_BATCH_MAX_ITEMS or chars + size > _EMBED_BATCH_MAX_CHARS
        ):
            batches.append(current)
            current = []
            chars = 0
        current.append(text)
        chars += size
    if current:
        batches.append(current)
    return batches


def _mock_vector(config_id: UUID, text: str, dimension: int) -> list[float]:
    seed = config_id.bytes + text.encode("utf-8")
    return [0.5 + value / 255 for value in shake_256(seed).digest(dimension)]
