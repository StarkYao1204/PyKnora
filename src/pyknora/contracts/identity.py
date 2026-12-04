"""M1 身份与租户隔离的契约：登录与账号视图、工作区与成员视图、注册审核、权限上下文，以及对外的端口。

只放数据形状和端口签名，不放实现。别的模块需要这些类型时，从本文件 import。

权限模型（两角色 + 文档归属）：
- ``WORKSPACE_ADMIN``：工作区内的全部能力——建库、改库、删库、管理成员、审核注册、
  模型配置与切换、代次运维；同时具备用户的全部能力。
- ``USER``：可往工作区任意知识库上传，只能看到、检索、修改、删除**自己上传的文档**。
库级授权表已下线：``GrantLevel`` 只表示动作级别（READ / WRITE / MANAGE），
用户在工作区内具备 READ 与 WRITE，MANAGE 仅管理员。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Sequence
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field, field_validator

from pyknora.contracts.common import Time
from pyknora.contracts.enums import ActorType, GrantLevel, Role, UserStatus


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


class RegistrationView(BaseModel):
    """自助注册的受理结果：账号已建立，等待管理员审核。"""

    user_id: uuid.UUID
    username: str
    status: UserStatus


class RegistrationReviewView(BaseModel):
    """待审 / 已审账号的视图，供管理员审核。"""

    user_id: uuid.UUID
    username: str
    display_name: str
    status: UserStatus
    created_at: Time
    review_reason: str | None = None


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

    @property
    def is_admin(self) -> bool:
        return self.role == Role.WORKSPACE_ADMIN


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


class RolePatch(BaseModel):
    role: Role


class MemberView(BaseModel):
    user: UserView
    workspace_id: uuid.UUID
    role: Role
    created_at: Time


class KbAccess(BaseModel):
    """知识库归属信息：普通用户只能访问 owner_user_id 是自己的库，管理员不受限。"""

    kb_id: uuid.UUID
    workspace_id: uuid.UUID
    owner_user_id: uuid.UUID | None = None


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
    """鉴权层用来分辨「库不存在」「库属于别的工作区」「库归属人」的只读端口。"""

    def find_kb_access(
        self,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> Awaitable[dict[uuid.UUID, KbAccess]]: ...

    def find_active_kbs(
        self,
        workspace_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> Awaitable[list[uuid.UUID]]: ...

    def find_kb_workspaces(
        self,
        kb_ids: Sequence[uuid.UUID],
        tx: object | None = None,
    ) -> Awaitable[dict[uuid.UUID, uuid.UUID]]: ...
