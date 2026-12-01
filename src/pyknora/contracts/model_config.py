"""Embedding 索引迁移计划数据契约。"""

import re
from datetime import UTC, datetime
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

_RFC3339_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)


class EmbeddingMigrationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: UUID
    workspace_id: UUID
    from_config_id: UUID
    to_config_id: UUID
    active_version_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: AwareDatetime

    @field_validator("created_at", mode="before")
    @classmethod
    def require_rfc3339_time(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str) or _RFC3339_TIME.fullmatch(value) is None:
            raise ValueError("创建时间必须是带时区的 RFC 3339 时间")
        return value

    @field_validator("created_at")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)
