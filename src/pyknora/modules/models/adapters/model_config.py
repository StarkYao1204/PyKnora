"""ModelConfigPort 实现：取指定工作区/用途的生效运行配置并解密密钥。

本期仅 EMBEDDING 用途。迁移计划存在时返回**目标配置**（不要求它当前 ACTIVE），
供后台重建与新旧配置切换使用；``switch_active`` 在调用方事务内完成切换。
密钥经信封加密落库，仅在调用方需要时解密为短生命周期 ModelRuntime。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ModelConfigStatus, ModelType
from pyknora.contracts.models import EmbeddingMigrationPlan, ModelRuntime
from pyknora.modules.models.config.models import ModelConfig
from pyknora.settings import Settings
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.security.envelope import decrypt_secret
from pyknora.shared.web.errors import invalid_state, not_found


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
        if model_type is ModelType.VISION:
            provider = s.vision_provider.strip() or "openai_compatible"
            model_name = s.vision_model.strip()
            endpoint = s.vision_endpoint.strip()
            if not model_name and not endpoint:
                return None
            return ModelRuntime(
                workspace_id=workspace_id,
                model_config_id=uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"pyknora/env-model/{workspace_id}/VISION/{model_name}",
                ),
                model_type=ModelType.VISION,
                config_version=0,
                provider=provider,
                endpoint=endpoint or "env://vision",
                model_name=model_name or "vision-model",
                api_key=SecretStr(s.vision_api_key or "env-placeholder"),
                timeout_ms=s.vision_timeout_ms,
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
            if migration_plan is not None:
                if model_type is not ModelType.EMBEDDING:
                    raise invalid_state("迁移计划只适用于 Embedding 配置。")
                if migration_plan.workspace_id != workspace_id:
                    raise not_found("迁移计划不属于当前工作区。")
                target = await session.get(ModelConfig, migration_plan.to_config_id)
                if (
                    target is None
                    or target.workspace_id != workspace_id
                    or target.model_type != model_type.value
                ):
                    raise not_found("迁移目标 Embedding 配置不存在。")
                return self._runtime_of(target)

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
            return self._runtime_of(config)

    def _runtime_of(self, config: ModelConfig) -> ModelRuntime:
        """ORM 配置 → 运行凭据（解密密钥、读取探测维度）。"""
        api_key = decrypt_secret(config.api_key_ciphertext, self._master_key, config.key_version)
        dimension: int | None = None
        if config.probe_result and isinstance(config.probe_result, dict):
            dimension = config.probe_result.get("embedding_dimension")
        return ModelRuntime(
            workspace_id=config.workspace_id,
            model_config_id=config.model_config_id,
            model_type=ModelType(config.model_type),
            config_version=config.config_version,
            provider=config.provider,
            endpoint=config.endpoint,
            model_name=config.model_name,
            api_key=SecretStr(api_key),
            timeout_ms=config.timeout_ms,
            embedding_dimension=dimension,
        )

    async def switch_active(
        self,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        model_config_id: uuid.UUID,
        tx: object,
    ) -> None:
        """在调用方事务内切换生效配置；不提交，失败随外层事务一起回滚。"""
        if not isinstance(tx, AsyncConnection):
            raise TypeError("配置切换要求 tx 是 AsyncConnection")
        scope = {
            "ws": workspace_id,
            "type": model_type.value,
            "id": model_config_id,
            "active": ModelConfigStatus.ACTIVE.value,
            "retired": ModelConfigStatus.RETIRED.value,
        }
        await tx.execute(
            text(
                "UPDATE model_configs SET status = :retired, updated_at = now() "
                "WHERE workspace_id = :ws AND model_type = :type "
                "AND status = :active AND model_config_id <> :id"
            ),
            scope,
        )
        switched = await tx.execute(
            text(
                "UPDATE model_configs SET status = :active, updated_at = now() "
                "WHERE workspace_id = :ws AND model_type = :type AND model_config_id = :id"
            ),
            scope,
        )
        if switched.rowcount != 1:
            raise not_found("迁移目标 Embedding 配置不存在。")
