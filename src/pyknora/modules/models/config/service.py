"""配置版本、探测指纹、启用规则。

本期仅 EMBEDDING 用途（02 §2.3），但接口按 model_type 通用，不硬编码单一
类型。草稿创建即加密 api_key（明文只在创建时出现一次）；探测由可注入的探测
端口完成并把 ProbeResult 写入 probe_result；激活要求已探测成功（否则
MODEL_PROBE_REQUIRED），并 retire 同用途旧 ACTIVE。默认探测配置的模型网关；
显式 mock provider 仍可离线使用。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Page
from pyknora.contracts.enums import (
    AuditOutcome,
    IndexConsistency,
    ModelConfigSource,
    ModelConfigStatus,
    ModelType,
    Role,
)
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.models import (
    EffectiveModelConfigsView,
    EffectiveModelConfigView,
    ModelConfigInput,
    ModelConfigSlotsView,
    ModelConfigView,
    ModelRuntime,
    ProbeResult,
)
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.models.config.crypto import encrypt_api_key
from pyknora.modules.models.config.models import ModelConfig
from pyknora.modules.models.config.probe import ModelProbe
from pyknora.modules.models.config.repository import ModelConfigRepository
from pyknora.modules.models.config.schemas import ChatModelOption
from pyknora.shared.security.envelope import decrypt_secret
from pyknora.shared.web.errors import conflict, forbidden, not_found

ProbePort = Callable[[ModelRuntime], Awaitable[ProbeResult]]


class ModelConfigService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        master_key: bytes,
        key_version: int,
        probe: ProbePort | None = None,
        audit: AuditPort | None = None,
        runtime_lookup: Callable[..., Awaitable[ModelRuntime]] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._master_key = master_key
        self._key_version = key_version
        self._probe = probe or ModelProbe()
        self._repo = ModelConfigRepository()
        self._audit = audit
        # 生效视图用的运行配置解析（与请求路径同一套 env/db 回落逻辑）。
        self._runtime_lookup = runtime_lookup

    async def _audit_config(self, ctx: AuthContext, action: str, config_id: uuid.UUID) -> None:
        if self._audit is None:
            return
        try:
            await self._audit.record(
                ctx, action, AuditOutcome.SUCCESS, target_type="MODEL_CONFIG", target_id=config_id
            )
        except Exception:  # noqa: BLE001 - 审计是旁路
            pass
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

    async def create_draft(
        self, ctx: AuthContext, model_type: ModelType, input: ModelConfigInput
    ) -> ModelConfigView:
        self._require_admin(ctx)
        ciphertext, masked = encrypt_api_key(
            input.api_key.get_secret_value(), self._master_key, self._key_version
        )
        for attempt in range(2):
            try:
                async with self._tx() as session:
                    # 锁工作区行后再取版本号，避免并发创建拿到同一个版本。
                    await self._repo.lock_workspace(session, ctx.workspace_id)
                    version = await self._repo.next_version(session, ctx.workspace_id, model_type)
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
            except IntegrityError:
                if attempt == 1:
                    raise conflict("INVALID_STATE", "模型配置版本分配冲突，请重试。") from None
        raise AssertionError("unreachable")

    async def list_versions(
        self, ctx: AuthContext, model_type: ModelType, limit: int, cursor: str | None
    ) -> Page[ModelConfigView]:
        self._require_admin(ctx)
        async with self._tx() as session:
            rows, next_cursor = await self._repo.list_page(
                session, ctx.workspace_id, model_type, limit, cursor
            )
        return Page(items=[self._to_view(c) for c in rows], next_cursor=next_cursor)

    async def effective_configs(self, ctx: AuthContext) -> EffectiveModelConfigsView:
        """组装四个用途的生效视图：env/db 来源、配置详情、探测与索引一致性。"""
        self._require_admin(ctx)
        items: list[EffectiveModelConfigView] = []
        async with self._tx() as session:
            for model_type in ModelType:
                db_active = await self._repo.get_active(session, ctx.workspace_id, model_type)
                probe = (
                    ProbeResult.model_validate(db_active.probe_result)
                    if db_active is not None and db_active.probe_result
                    else None
                )
                view = EffectiveModelConfigView(
                    model_type=model_type,
                    ready=False,
                    probe=probe,
                )
                if self._runtime_lookup is not None:
                    try:
                        runtime = await self._runtime_lookup(ctx.workspace_id, model_type, None)
                    except Exception:  # noqa: BLE001 - 未配置即 ready=false
                        runtime = None
                    if runtime is not None:
                        view = EffectiveModelConfigView(
                            model_type=model_type,
                            ready=True,
                            source=(
                                ModelConfigSource.ENV
                                if runtime.config_version == 0
                                else ModelConfigSource.DB
                            ),
                            model_config_id=runtime.model_config_id,
                            config_version=runtime.config_version,
                            provider=runtime.provider,
                            model_name=runtime.model_name,
                            endpoint=runtime.endpoint,
                            probe=probe,
                        )
                    elif db_active is not None:
                        view = view.model_copy(
                            update={
                                "model_config_id": db_active.model_config_id,
                                "config_version": db_active.config_version,
                                "provider": db_active.provider,
                                "model_name": db_active.model_name,
                                "endpoint": db_active.endpoint,
                            }
                        )
                if model_type is ModelType.EMBEDDING:
                    view = await self._with_index_consistency(session, ctx.workspace_id, view)
                items.append(view)
        return EffectiveModelConfigsView(items=items)

    async def _with_index_consistency(
        self, session: AsyncSession, workspace_id: uuid.UUID, view: EffectiveModelConfigView
    ) -> EffectiveModelConfigView:
        try:
            row = (
                await session.execute(
                    text(
                        "SELECT id, config_fingerprint FROM index_generations "
                        "WHERE workspace_id = :ws AND status = 'ACTIVE' "
                        "ORDER BY activated_at DESC NULLS LAST LIMIT 1"
                    ),
                    {"ws": workspace_id},
                )
            ).first()
        except Exception:  # noqa: BLE001 - 局部测试库可能没有该表
            row = None
        if row is None:
            return view.model_copy(update={"index_consistency": IndexConsistency.UNKNOWN})
        fingerprint = row.config_fingerprint or {}
        indexed_config = fingerprint.get("embedding_config_id")
        if not view.model_config_id or indexed_config is None:
            consistency = IndexConsistency.UNKNOWN
        elif str(indexed_config) == str(view.model_config_id):
            consistency = IndexConsistency.MATCH
        else:
            consistency = IndexConsistency.MISMATCH
        return view.model_copy(
            update={
                "index_consistency": consistency,
                "active_generation_id": row.id,
            }
        )

    async def list_slots(self, ctx: AuthContext) -> ModelConfigSlotsView:
        self._require_admin(ctx)
        items: list[ModelConfigView] = []
        async with self._tx() as session:
            for model_type in ModelType:
                active = await self._repo.get_active(session, ctx.workspace_id, model_type)
                if active is not None:
                    items.append(self._to_view(active))
        return ModelConfigSlotsView(items=items)

    async def list_chat_options(
        self, ctx: AuthContext, limit: int, cursor: str | None
    ) -> Page[ChatModelOption]:
        if ctx.role is None:
            raise forbidden()
        async with self._tx() as session:
            rows, next_cursor = await self._repo.list_page(
                session, ctx.workspace_id, ModelType.CHAT, limit, cursor, probed_only=True
            )
        return Page(
            items=[
                ChatModelOption(
                    model_config_id=config.model_config_id,
                    model_name=config.model_name,
                    provider=config.provider,
                    active=config.status == ModelConfigStatus.ACTIVE.value,
                )
                for config in rows
            ],
            next_cursor=next_cursor,
        )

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
        async with self._tx() as session:
            config = await self._repo.get(session, ctx.workspace_id, model_config_id)
            if config is None or config.model_type != model_type.value:
                raise not_found()
            config.probe_result = result.model_dump(mode="json")
            await session.flush()
        return result

    async def activate(
        self, ctx: AuthContext, model_type: ModelType, model_config_id: uuid.UUID
    ) -> ModelConfigView:
        self._require_admin(ctx)
        view = await self._activate(ctx.workspace_id, model_type, model_config_id)
        await self._audit_config(ctx, "MODEL_CONFIG_ACTIVATED", model_config_id)
        return view

    async def switch_chat(self, ctx: AuthContext, model_config_id: uuid.UUID) -> ModelConfigView:
        """切换工作区生效的 CHAT 模型：仅管理员（会影响工作区全部成员）。"""
        self._require_admin(ctx)
        view = await self._activate(ctx.workspace_id, ModelType.CHAT, model_config_id)
        await self._audit_config(ctx, "CHAT_MODEL_SWITCHED", model_config_id)
        return view

    async def _activate(
        self, workspace_id: uuid.UUID, model_type: ModelType, model_config_id: uuid.UUID
    ) -> ModelConfigView:
        try:
            async with self._tx() as session:
                await self._repo.lock_workspace(session, workspace_id)
                config = await self._repo.get(session, workspace_id, model_config_id)
                if config is None or config.model_type != model_type.value:
                    raise not_found()
                if not config.probe_result or not config.probe_result.get("ok"):
                    raise conflict("MODEL_PROBE_REQUIRED", "启用前须先探测成功。")
                if model_type is ModelType.EMBEDDING:
                    # 已有索引代次时禁止直接换 Embedding：必须走重建并切换。
                    try:
                        generations = await session.scalar(
                            text("SELECT COUNT(*) FROM index_generations WHERE workspace_id = :ws"),
                            {"ws": workspace_id},
                        )
                    except Exception:  # noqa: BLE001 - 局部测试库可能没有该表，视为无代次
                        generations = 0
                    if (
                        int(generations or 0) > 0
                        and config.status != ModelConfigStatus.ACTIVE.value
                    ):
                        raise conflict(
                            "MODEL_MIGRATION_REQUIRED",
                            "已有索引使用旧 Embedding 配置：请通过“重建并切换”完成迁移。",
                        )
                active = await self._repo.get_active(session, workspace_id, model_type)
                if active is not None and active.model_config_id != config.model_config_id:
                    active.status = ModelConfigStatus.RETIRED.value
                    # 先落库退役，再启用新配置，避免部分唯一索引在语句顺序上冲突。
                    await session.flush()
                config.status = ModelConfigStatus.ACTIVE.value
                await session.flush()
        except IntegrityError:
            # 部分唯一索引兜底：并发启用同一用途时只有一个能成功。
            raise conflict("INVALID_STATE", "该用途已有其他生效配置，请刷新后重试。") from None
        return self._to_view(config)
