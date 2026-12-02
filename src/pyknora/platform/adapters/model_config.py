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
from pyknora.contracts.model_config import EmbeddingMigrationPlan, ModelRuntime
from pyknora.platform.model_config.models import ModelConfig
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.security.envelope import decrypt_secret
from pyknora.shared.web.errors import not_found


class ModelConfigAdapter:
    def __init__(
        self, session_factory: sessionmaker[AsyncSession], master_key: bytes
    ) -> None:
        self._session_factory = session_factory
        self._master_key = master_key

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
