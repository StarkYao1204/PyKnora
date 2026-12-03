"""ModelConfigPort 实现：取指定工作区/用途的生效运行配置并解密密钥。

本期仅 EMBEDDING 用途；migration_plan 参数在 S-A5（索引迁移）细化，这里保留
签名。密钥经信封加密落库，仅在调用方需要时解密为短生命周期 ModelRuntime。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ModelConfigStatus, ModelType
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelRuntime
from pyknora.modules.models.config.models import ModelConfig
from pyknora.settings import Settings
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.security.envelope import decrypt_secret
from pyknora.shared.web.errors import not_found


class ModelConfigAdapter:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        master_key: bytes,
        settings: Settings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._master_key = master_key
        self._settings = settings

    def _from_env(self, workspace_id: uuid.UUID, model_type: ModelType) -> ModelRuntime | None:
        """从 .env 环境变量构造默认 ModelRuntime（开箱即用）；未配置返回 None。"""
        s = self._settings
        if s is None:
            return None
        if model_type == ModelType.CHAT and (s.chat_provider or s.chat_model):
            provider = (s.chat_provider or "openai").strip()
            model_name = (s.chat_model or "mock-chat-v1").strip()
            endpoint = s.chat_base_url.strip() or "env://chat"
            return ModelRuntime(
                workspace_id=workspace_id,
                model_config_id=uuid.uuid5(
                    uuid.NAMESPACE_URL, f"pyknora/env-model/{workspace_id}/CHAT/{model_name}"
                ),
                model_type=ModelType.CHAT,
                config_version=0,
                provider=provider,
                endpoint=endpoint,
                model_name=model_name,
                api_key=SecretStr(s.chat_api_key or "env-placeholder"),
                timeout_ms=s.chat_timeout_ms,
                embedding_dimension=None,
            )
        if model_type == ModelType.EMBEDDING and (s.embedding_provider or s.embedding_model):
            provider = (s.embedding_provider or "openai_compatible").strip()
            model_name = (s.embedding_model or "mock-embedding-v1").strip()
            endpoint = s.embedding_base_url.strip() or "env://embedding"
            return ModelRuntime(
                workspace_id=workspace_id,
                model_config_id=uuid.uuid5(
                    uuid.NAMESPACE_URL, f"pyknora/env-model/{workspace_id}/EMBEDDING/{model_name}"
                ),
                model_type=ModelType.EMBEDDING,
                config_version=0,
                provider=provider,
                endpoint=endpoint,
                model_name=model_name,
                api_key=SecretStr(s.embedding_api_key or "env-placeholder"),
                timeout_ms=s.embedding_timeout_ms,
                embedding_dimension=s.embedding_dimension,
            )
        if model_type == ModelType.RERANK and (s.rerank_provider or s.rerank_model):
            provider = (s.rerank_provider or "openai_compatible").strip()
            model_name = (s.rerank_model or "qwen3-rerank").strip()
            endpoint = s.rerank_base_url.strip() or "env://rerank"
            return ModelRuntime(
                workspace_id=workspace_id,
                model_config_id=uuid.uuid5(
                    uuid.NAMESPACE_URL, f"pyknora/env-model/{workspace_id}/RERANK/{model_name}"
                ),
                model_type=ModelType.RERANK,
                config_version=0,
                provider=provider,
                endpoint=endpoint,
                model_name=model_name,
                # 百炼的 Key 是账号级的，rerank 未单独配置时依次回退到通用凭据
                api_key=SecretStr(
                    s.rerank_api_key
                    or s.dashscope_api_key
                    or s.embedding_api_key
                    or "env-placeholder"
                ),
                timeout_ms=s.rerank_timeout_ms,
                embedding_dimension=None,
            )
        return None

    @asynccontextmanager
    async def _session(self, tx: Transaction | None) -> AsyncIterator[AsyncSession]:
        if tx is not None:
            yield tx.session
        else:
            session = self._session_factory()
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    async def get_runtime(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> ModelRuntime:
        async with self._session(None) as session:
            config = (
                await session.execute(
                    select(ModelConfig).where(
                        ModelConfig.workspace_id == workspace_id,
                        ModelConfig.model_type == model_type.value,
                        ModelConfig.status == ModelConfigStatus.ACTIVE.value,
                    )
                )
            ).scalar_one_or_none()
            if config is None:
                env_runtime = self._from_env(workspace_id, model_type)
                if env_runtime is not None:
                    return env_runtime
                raise not_found("该工作区暂无生效的模型配置。")
            api_key = decrypt_secret(
                config.api_key_ciphertext, self._master_key, config.key_version
            )
            dimension: int | None = None
            if config.probe_result and isinstance(config.probe_result, dict):
                dimension = config.probe_result.get("embedding_dimension")
            return ModelRuntime(
                workspace_id=workspace_id,
                model_config_id=config.model_config_id,
                model_type=model_type,
                config_version=config.config_version,
                provider=config.provider,
                endpoint=config.endpoint,
                model_name=config.model_name,
                api_key=SecretStr(api_key),
                timeout_ms=config.timeout_ms,
                embedding_dimension=dimension,
            )
