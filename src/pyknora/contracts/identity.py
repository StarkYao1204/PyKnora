"""M1 身份与租户隔离的契约：登录与账号视图、工作区与成员视图、权限上下文，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Sequence
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field, field_validator

from pyknora.contracts.common import Time
from pyknora.contracts.enums import ActorType, GrantLevel, Role


class LoginInput(BaseModel):
    username: str
    password: str


class UserView(BaseModel):
    user_id: uuid.UUID
    username: str
    display_name: str


class SessionView(BaseModel):
    user: UserView
    expires_at: Time
    csrf_token: str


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


@runtime_checkable
class AuthzPort(Protocol):
    def resolve(
        self, principal: AuthPrincipal, workspace_id: uuid.UUID, request_id: uuid.UUID
    ) -> Awaitable[AuthContext]: ...

    def require_kbs(
        self, ctx: AuthContext, kb_ids: Sequence[uuid.UUID], action: GrantLevel
    ) -> Awaitable[AuthorizedScope]: ...

    def recheck_actor(
        self,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
        tx: object | None = None,
    ) -> Awaitable[AuthorizedScope]: ...

    def grant_creator(
        self, ctx: AuthContext, kb_id: uuid.UUID, tx: object | None = None
    ) -> Awaitable[KbGrantView]: ...

    def require_can_create_knowledge_base(
        self, ctx: AuthContext, tx: object | None = None
    ) -> Awaitable[None]: ...


@runtime_checkable
class ChatScopePort(Protocol):
    def assert_owner(
        self, workspace_id: uuid.UUID, session_id: uuid.UUID, user_id: uuid.UUID
    ) -> Awaitable[None]: ...


@runtime_checkable
class KnowledgeScopePort(Protocol):
    def find_active_kbs(
        self,
        workspace_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> Awaitable[list[uuid.UUID]]: ...
