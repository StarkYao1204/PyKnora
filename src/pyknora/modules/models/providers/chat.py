"""Chat 模型适配器：统一基于 LangChain ``init_chat_model`` 初始化，解耦具体厂商。

不再使用 ``ChatDeepSeek`` 等厂商硬编码类；通过 ``ModelRuntime``（来自 DB 或 ``.env``）
动态初始化任意 LangChain 支持的 Chat 模型（如 ``openai``、``deepseek`` 等 OpenAI 兼容协议），
同时保留 ``provider="mock"`` 供本地离线与自动化测试使用。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage

from pyknora.contracts.enums import ModelType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.models import ModelRuntime
from pyknora.contracts.runtime import CancelSignal


class ChatProvider:
    """统一 Chat 推理入口：支持 ``init_chat_model`` 与离线 ``mock``。"""

    def __init__(
        self,
        get_runtime: Callable[[UUID, ModelType, Any], Awaitable[ModelRuntime]],
        *,
        default_temperature: float = 0.2,
    ) -> None:
        self._get_runtime = get_runtime
        self._default_temperature = default_temperature

    def _build_langchain_model(self, runtime: ModelRuntime) -> Any:
        provider = runtime.provider.casefold()
        model_provider = "openai" if provider in {"openai_compatible", "openai"} else provider
        model_name = runtime.model_name.casefold()

        # 某些模型（如 kimi-k3 系列）不支持 temperature 参数，
        # 为了通用兼容，默认不传 temperature，让模型用自己的默认值。
        kwargs: dict[str, Any] = {
            "model": runtime.model_name,
            "model_provider": model_provider,
            "timeout": max(1.0, runtime.timeout_ms / 1000.0),
        }
        # 只有明确支持的模型族才显式传 temperature
        _supports_temp = (
            "kimi-k3" not in model_name
            and "deepseek-reasoner" not in model_name
        )
        if _supports_temp:
            kwargs["temperature"] = self._default_temperature

        api_key = runtime.api_key.get_secret_value()
        if api_key and api_key != "env-placeholder":
            kwargs["api_key"] = api_key
        endpoint = runtime.endpoint.strip()
        if endpoint and not endpoint.startswith("env://"):
            kwargs["base_url"] = endpoint
        return init_chat_model(**kwargs)

    async def generate_answer(
        self,
        ctx: AuthContext,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> tuple[str, str]:
        """调用当前工作区生效的 Chat 模型生成答复，返回 ``(answer_text, model_name)``。"""
        runtime = await self._get_runtime(ctx.workspace_id, ModelType.CHAT, None)
        if runtime.provider.casefold() == "mock":
            # 离线确定性回答：摘要引用片段，便于无外网/无 Key 时端到端验收
            return (
                f"[Mock Chat · {runtime.model_name}] 已基于授权证据生成答复：\n{user_prompt[:300]}",
                runtime.model_name,
            )

        llm = self._build_langchain_model(runtime)
        response = await llm.ainvoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        content = response.content if isinstance(response.content, str) else str(response.content)
        return content, runtime.model_name

    async def astream_answer(
        self,
        ctx: AuthContext,
        *,
        system_prompt: str,
        user_prompt: str,
        cancel: CancelSignal,
    ) -> AsyncIterator[str]:
        """逐段产出模型答复；每段前检查取消信号，取消后立即停止生成。"""
        runtime = await self._get_runtime(ctx.workspace_id, ModelType.CHAT, None)
        if runtime.provider.casefold() == "mock":
            answer = (
                f"[Mock Chat · {runtime.model_name}] 已基于授权证据生成答复：\n{user_prompt[:300]}"
            )
            for offset in range(0, len(answer), 12):
                if cancel.is_cancelled():
                    return
                await asyncio.sleep(0)
                yield answer[offset : offset + 12]
            return

        llm = self._build_langchain_model(runtime)
        async for chunk in llm.astream(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        ):
            if cancel.is_cancelled():
                return
            content = chunk.content if isinstance(chunk.content, str) else str(chunk.content)
            if content:
                yield content
