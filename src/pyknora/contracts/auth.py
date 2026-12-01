"""身份、成员、库授权以及供跨域端口使用的权限上下文。"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

from pyknora.contracts.common import Time, UserView
from pyknora.contracts.enums import ActorType, GrantLevel, Role


class AuthPrincipal(BaseModel):
    user_id: uuid.UUID
    auth_session_id: uuid.UUID


class AuthContext(BaseModel):
    request_id: uuid.UUID
    actor_type: ActorType
    actor_id: uuid.UUID
    workspace_id: uuid.UUID
    role: Role | None = None
    auth_session_id: uuid.UUID | None = None


class AuthorizedScope(BaseModel):
    context: AuthContext
    kb_ids: list[uuid.UUID] = Field(default_factory=list)
    action: GrantLevel

    @field_validator("kb_ids")
    @classmethod
    def _deduplicate(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(value))


class WorkspaceView(BaseModel):
    workspace_id: uuid.UUID
    name: str
    role: Role
    can_create_kb: bool


class MemberInput(BaseModel):
    user_id: uuid.UUID
    role: Role
    can_create_kb: bool | None = None


class RolePatch(BaseModel):
    role: Role | None = None
    can_create_kb: bool | None = None


class MemberView(BaseModel):
    user: UserView
    workspace_id: uuid.UUID
    role: Role
    can_create_kb: bool
    created_at: Time


class KbGrantInput(BaseModel):
    level: GrantLevel


class KbGrantView(BaseModel):
    workspace_id: uuid.UUID
    kb_id: uuid.UUID
    user_id: uuid.UUID
    level: GrantLevel
