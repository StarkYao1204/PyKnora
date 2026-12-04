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
    """调用任意 OpenAI 兼容的 /embeddings 接口（支持 .env 或 DB 配置）。"""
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

    # 百炼 /embeddings 单次最多 10 条（batch size is invalid, it should not be larger than 10）。
    # 分批发送，按批内 index 排序后拼回原顺序，保持与调用方 texts 一一对应。
    batch_size = 10
    vectors: list[list[float]] = []
    dimension = 0
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for start in range(0, len(texts), batch_size):
            chunk = list(texts[start : start + batch_size])
            resp = await client.post(
                url,
                json={"model": getattr(runtime, "model_name", ""), "input": chunk},
                headers=headers,
            )
            resp.raise_for_status()
            payload = resp.json()
            items = sorted(payload["data"], key=lambda item: item.get("index", 0))
            batch_vectors = [[float(v) for v in item["embedding"]] for item in items]
            if len(batch_vectors) != len(chunk):
                raise ValueError("Embedding 接口返回数量与请求数量不一致")
            if dimension == 0:
                dimension = len(batch_vectors[0])
            elif any(len(vector) != dimension for vector in batch_vectors):
                raise ValueError("Embedding 接口返回的向量维度不一致")
            vectors.extend(batch_vectors)
    if not vectors:
        raise ValueError("Embedding 接口返回空向量列表")
    return EmbeddingBatch(
        model_config_id=runtime.model_config_id,
        dimension=dimension,
        vectors=vectors,
    )


def _mock_vector(config_id: UUID, text: str, dimension: int) -> list[float]:
    seed = config_id.bytes + text.encode("utf-8")
    return [0.5 + value / 255 for value in shake_256(seed).digest(dimension)]
