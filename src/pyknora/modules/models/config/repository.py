"""model_configs 读写：版本号、列表、状态切换。

版本号按 (workspace_id, model_type) 内 max(config_version)+1 递增，起始 1；
同租户同用途同一时刻仅一个 ACTIVE。分页沿用 keyset（created_at + 主键降序），
cursor 用不透明 base64url 编码，查询本身强制带 workspace_id 与 model_type，
故游标天然绑定租户与筛选。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.contracts.enums import ModelConfigStatus, ModelType
from pyknora.modules.models.config.models import ModelConfig
from pyknora.shared.web.pagination import decode_cursor, encode_cursor


def encode_keyset(created_at: datetime, key: uuid.UUID) -> str:
    return encode_cursor(f"{created_at.isoformat()}|{key}")


def decode_keyset(cursor: str) -> tuple[datetime, uuid.UUID]:
    raw = decode_cursor(cursor)
    dt_part, _, key_part = raw.partition("|")
    return datetime.fromisoformat(dt_part), uuid.UUID(key_part)


class ModelConfigRepository:
    async def lock_workspace(self, session: AsyncSession, workspace_id: uuid.UUID) -> None:
        """串行化同一工作区的配置版本分配与启用（SQLite 不支持行锁时跳过）。"""
        if session.get_bind().dialect.name == "sqlite":
            return
        await session.execute(
            text("SELECT 1 FROM workspaces WHERE workspace_id = :ws FOR UPDATE"),
            {"ws": workspace_id},
        )

    async def next_version(
        self, session: AsyncSession, workspace_id: uuid.UUID, model_type: ModelType
    ) -> int:
        result = await session.execute(
            select(func.coalesce(func.max(ModelConfig.config_version), 0)).where(
                ModelConfig.workspace_id == workspace_id,
                ModelConfig.model_type == model_type.value,
            )
        )
        return result.scalar_one() + 1

    async def add(self, session: AsyncSession, config: ModelConfig) -> ModelConfig:
        session.add(config)
        await session.flush()
        return config

    async def get(
        self, session: AsyncSession, workspace_id: uuid.UUID, model_config_id: uuid.UUID
    ) -> ModelConfig | None:
        result = await session.execute(
            select(ModelConfig).where(
                ModelConfig.workspace_id == workspace_id,
                ModelConfig.model_config_id == model_config_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_active(
        self, session: AsyncSession, workspace_id: uuid.UUID, model_type: ModelType
    ) -> ModelConfig | None:
        result = await session.execute(
            select(ModelConfig).where(
                ModelConfig.workspace_id == workspace_id,
                ModelConfig.model_type == model_type.value,
                ModelConfig.status == ModelConfigStatus.ACTIVE.value,
            )
        )
        return result.scalar_one_or_none()

    async def list_page(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        model_type: ModelType,
        limit: int,
        cursor: str | None,
        *,
        probed_only: bool = False,
    ) -> tuple[list[ModelConfig], str | None]:
        q = select(ModelConfig).where(
            ModelConfig.workspace_id == workspace_id,
            ModelConfig.model_type == model_type.value,
        )
        if probed_only:
            q = q.where(ModelConfig.probe_result["ok"].as_boolean().is_(True))
        if cursor:
            c_dt, c_id = decode_keyset(cursor)
            q = q.where(
                or_(
                    ModelConfig.created_at < c_dt,
                    and_(
                        ModelConfig.created_at == c_dt,
                        ModelConfig.model_config_id < c_id,
                    ),
                )
            )
        q = q.order_by(ModelConfig.created_at.desc(), ModelConfig.model_config_id.desc()).limit(
            limit + 1
        )
        rows = list((await session.execute(q)).scalars())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_keyset(last.created_at, last.model_config_id)
        return rows, next_cursor
