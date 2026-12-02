"""配置版本、探测指纹、启用规则。

本期仅 EMBEDDING 用途（02 §2.3），但接口按 model_type 通用，不硬编码单一
类型。草稿创建即加密 api_key（明文只在创建时出现一次）；探测由可注入的探测
端口完成并把 ProbeResult 写入 probe_result；激活要求已探测成功（否则
MODEL_PROBE_REQUIRED），并 retire 同用途旧 ACTIVE。探测端口默认 mock_probe，
C 的 ModelProviderPort.probe 就绪后由装配层注入真实实现。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.auth import AuthContext
from pyknora.contracts.common import Page
from pyknora.contracts.enums import ModelConfigStatus, ModelType, Role
from pyknora.contracts.model_config import (
    ModelConfigInput,
    ModelConfigSlotsView,
    ModelConfigView,
    ModelRuntime,
    ProbeResult,
)
from pyknora.platform.model_config.crypto import encrypt_api_key
from pyknora.platform.model_config.models import ModelConfig
from pyknora.platform.model_config.repository import ModelConfigRepository
from pyknora.shared.security.envelope import decrypt_secret
from pyknora.shared.web.errors import conflict, forbidden, not_found

ProbePort = Callable[[ModelRuntime], Awaitable[ProbeResult]]


async def mock_probe(runtime: ModelRuntime) -> ProbeResult:
    """默认探测：模拟成功，EMBEDDING 返回固定维度 768；真实实现由 C 提供。"""
    return ProbeResult(
        ok=True,
        latency_ms=10,
        checked_at=datetime.now(UTC),
        embedding_dimension=768 if runtime.model_type == ModelType.EMBEDDING else None,
    )


class ModelConfigService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        master_key: bytes,
        key_version: int,
        probe: ProbePort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._master_key = master_key
        self._key_version = key_version
        self._probe = probe or mock_probe
        self._repo = ModelConfigRepository()

    @asynccontextmanager
    async def _tx(self):
        session = self._session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    def _require_admin(self, ctx: AuthContext) -> None:
        if ctx.role != Role.WORKSPACE_ADMIN:
            raise forbidden()

    def _to_view(self, config: ModelConfig) -> ModelConfigView:
        last_probe = None
        if config.probe_result:
            last_probe = ProbeResult.model_validate(config.probe_result)
        return ModelConfigView(
            model_config_id=config.model_config_id,
            workspace_id=config.workspace_id,
            model_type=ModelType(config.model_type),
            config_version=config.config_version,
            provider=config.provider,
            endpoint=config.endpoint,
            model_name=config.model_name,
            api_key_masked=config.api_key_masked,
            timeout_ms=config.timeout_ms,
            status=ModelConfigStatus(config.status),
            last_probe=last_probe,
        )

    def _build_runtime(self, config: ModelConfig) -> ModelRuntime:
        api_key = decrypt_secret(
            config.api_key_ciphertext, self._master_key, config.key_version
        )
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

    async def create_draft(
        self, ctx: AuthContext, model_type: ModelType, input: ModelConfigInput
    ) -> ModelConfigView:
        self._require_admin(ctx)
        ciphertext, masked = encrypt_api_key(
            input.api_key.get_secret_value(), self._master_key, self._key_version
        )
        async with self._tx() as session:
            version = await self._repo.next_version(
                session, ctx.workspace_id, model_type
            )
            config = ModelConfig(
                model_config_id=uuid.uuid4(),
                workspace_id=ctx.workspace_id,
                model_type=model_type.value,
                config_version=version,
                provider=input.provider,
                endpoint=input.endpoint,
                model_name=input.model_name,
                api_key_ciphertext=ciphertext,
                api_key_masked=masked,
                key_version=self._key_version,
                timeout_ms=input.timeout_ms,
                status=ModelConfigStatus.DRAFT.value,
                probe_result=None,
            )
            await self._repo.add(session, config)
        return self._to_view(config)

    async def list_versions(
        self, ctx: AuthContext, model_type: ModelType, limit: int, cursor: str | None
    ) -> Page[ModelConfigView]:
        self._require_admin(ctx)
        async with self._tx() as session:
            rows, next_cursor = await self._repo.list_page(
                session, ctx.workspace_id, model_type, limit, cursor
            )
        return Page(items=[self._to_view(c) for c in rows], next_cursor=next_cursor)

    async def list_slots(self, ctx: AuthContext) -> ModelConfigSlotsView:
        self._require_admin(ctx)
        items: list[ModelConfigView] = []
        async with self._tx() as session:
            for model_type in ModelType:
                active = await self._repo.get_active(
                    session, ctx.workspace_id, model_type
                )
                if active is not None:
                    items.append(self._to_view(active))
        return ModelConfigSlotsView(items=items)

    async def get_version(
        self, ctx: AuthContext, model_type: ModelType, model_config_id: uuid.UUID
    ) -> ModelConfigView:
        self._require_admin(ctx)
        async with self._tx() as session:
            config = await self._repo.get(session, ctx.workspace_id, model_config_id)
            if config is None or config.model_type != model_type.value:
                raise not_found()
        return self._to_view(config)

    async def delete_version(
        self, ctx: AuthContext, model_type: ModelType, model_config_id: uuid.UUID
    ) -> None:
        self._require_admin(ctx)
        async with self._tx() as session:
            config = await self._repo.get(session, ctx.workspace_id, model_config_id)
            if config is None or config.model_type != model_type.value:
                raise not_found()
            if config.status == ModelConfigStatus.ACTIVE.value:
                raise conflict("INVALID_STATE", "生效中的配置版本不能撤销。")
            await session.delete(config)
            await session.flush()

    async def probe(
        self, ctx: AuthContext, model_type: ModelType, model_config_id: uuid.UUID
    ) -> ProbeResult:
        self._require_admin(ctx)
        async with self._tx() as session:
            config = await self._repo.get(session, ctx.workspace_id, model_config_id)
            if config is None or config.model_type != model_type.value:
                raise not_found()
            runtime = self._build_runtime(config)
            result = await self._probe(runtime)
            config.probe_result = result.model_dump(mode="json")
            await session.flush()
        return result

    async def activate(
        self, ctx: AuthContext, model_type: ModelType, model_config_id: uuid.UUID
    ) -> ModelConfigView:
        self._require_admin(ctx)
        async with self._tx() as session:
            config = await self._repo.get(session, ctx.workspace_id, model_config_id)
            if config is None or config.model_type != model_type.value:
                raise not_found()
            if not config.probe_result or not config.probe_result.get("ok"):
                raise conflict("MODEL_PROBE_REQUIRED", "启用前须先探测成功。")
            active = await self._repo.get_active(session, ctx.workspace_id, model_type)
            if active is not None and active.model_config_id != config.model_config_id:
                active.status = ModelConfigStatus.RETIRED.value
            config.status = ModelConfigStatus.ACTIVE.value
            await session.flush()
        return self._to_view(config)
