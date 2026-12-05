"""工作区成员管理。

成员的增、改角色、启停、重置口令；所有变更入口要求 WORKSPACE_ADMIN，并保证工作区
始终至少保留一位启用的管理员。库级授权已下线（见 adapters/authz.py 的模块说明）。
"""

from __future__ import annotations

import uuid
from asyncio import to_thread
from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Page
from pyknora.contracts.enums import AuditOutcome, Role, UserStatus
from pyknora.contracts.identity import (
    AuthContext,
    AuthPrincipal,
    RolePatch,
    UserView,
    WorkspaceView,
)
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.repository import AuthSessionRepository, UserRepository
from pyknora.modules.identity.tenancy.models import WorkspaceMember
from pyknora.modules.identity.tenancy.repository import (
    MemberRepository,
    WorkspaceRepository,
)
from pyknora.modules.identity.tenancy.schemas import CreateWorkspaceUserInput, WorkspaceMemberView
from pyknora.shared.security.passwords import hash_password
from pyknora.shared.web.errors import conflict, forbidden, not_found


def _user_view(user: User) -> UserView:
    return UserView(user_id=user.user_id, username=user.username, display_name=user.display_name)


def _member_view(member: WorkspaceMember, user: UserView) -> WorkspaceMemberView:
    return WorkspaceMemberView(
        user=user,
        workspace_id=member.workspace_id,
        role=Role(member.role),
        created_at=member.created_at,
        enabled=member.enabled,
    )


class TenancyService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        audit: AuditPort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._audit = audit
        self._workspaces = WorkspaceRepository()
        self._members = MemberRepository()
        self._users = UserRepository()
        self._sessions = AuthSessionRepository()

    async def _audit_member(self, ctx: AuthContext, action: str, user_id: uuid.UUID) -> None:
        if self._audit is None:
            return
        try:
            await self._audit.record(
                ctx, action, AuditOutcome.SUCCESS, target_type="USER", target_id=user_id
            )
        except Exception:  # noqa: BLE001 - 审计是旁路
            pass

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

    @staticmethod
    def _require_admin(ctx: AuthContext) -> None:
        if not ctx.is_admin:
            raise forbidden()

    async def is_enabled_member(self, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """账号是否是该工作区里启用的成员。

        供别的入口做归属校验（例如管理员替某个成员建个人知识库时），
        避免把资源挂到一个不存在或已停用的账号上。
        """
        async with self._tx() as session:
            member = await self._members.get(session, workspace_id, user_id)
        return member is not None and member.enabled

    async def list_workspaces(
        self, principal: AuthPrincipal, limit: int, cursor: str | None
    ) -> Page[WorkspaceView]:
        """我加入的工作区。一个账号只属一个工作区，所以通常只有一条。"""
        async with self._tx() as session:
            rows, next_cursor = await self._workspaces.list_by_member_page(
                session, principal.user_id, limit, cursor
            )
        items = [
            WorkspaceView(workspace_id=ws.workspace_id, name=ws.name, role=Role(member.role))
            for member, ws in rows
        ]
        return Page(items=items, next_cursor=next_cursor)

    async def get_workspace(self, ctx: AuthContext) -> WorkspaceView:
        async with self._tx() as session:
            ws = await self._workspaces.get(session, ctx.workspace_id)
            if ws is None or ws.deleted_at is not None:
                raise not_found()
            member = await self._members.get(session, ctx.workspace_id, ctx.actor_id)
            if member is None or not member.enabled:
                raise forbidden()
        return WorkspaceView(workspace_id=ws.workspace_id, name=ws.name, role=Role(member.role))

    async def list_members(
        self, ctx: AuthContext, limit: int, cursor: str | None
    ) -> Page[WorkspaceMemberView]:
        self._require_admin(ctx)
        async with self._tx() as session:
            rows, next_cursor = await self._members.list_page(
                session, ctx.workspace_id, limit, cursor
            )
        items = [_member_view(member, _user_view(user)) for member, user in rows]
        return Page(items=items, next_cursor=next_cursor)

    async def create_workspace_user(
        self, ctx: AuthContext, body: CreateWorkspaceUserInput
    ) -> WorkspaceMemberView:
        """管理员直接建号：账号建好即是激活状态，并加入本工作区。"""
        self._require_admin(ctx)
        password_hash = await to_thread(hash_password, body.password.get_secret_value())
        try:
            async with self._tx() as session:
                await self._lock_admin_membership(session, ctx)
                if await self._users.get_by_username(session, body.username) is not None:
                    raise conflict("USERNAME_TAKEN", "该用户名已被使用。")
                user = User(
                    user_id=uuid.uuid4(),
                    username=body.username,
                    display_name=body.display_name or body.username,
                    password_hash=password_hash,
                    status=UserStatus.ACTIVE.value,
                )
                await self._users.add(session, user)
                member = WorkspaceMember(
                    workspace_id=ctx.workspace_id,
                    user_id=user.user_id,
                    role=body.role.value,
                )
                await self._members.add(session, member)
                view = _member_view(member, _user_view(user))
        except IntegrityError:
            # Another workspace can claim the same username before this transaction inserts it.
            raise conflict("USERNAME_TAKEN", "该用户名已被使用。") from None
        await self._audit_member(ctx, "MEMBER_CREATED", view.user.user_id)
        return view

    async def patch_member(
        self, ctx: AuthContext, user_id: uuid.UUID, patch: RolePatch
    ) -> WorkspaceMemberView:
        """改角色（管理员 ↔ 用户）。"""
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise not_found()
            user = await self._users.get_by_id(session, user_id)
            if patch.role != Role(member.role):
                await self._guard_last_admin(session, ctx.workspace_id, member)
                member.role = patch.role.value
            await session.flush()
        await self._audit_member(ctx, "MEMBER_ROLE_CHANGED", user_id)
        return _member_view(member, _user_view(user))

    async def set_member_access(
        self, ctx: AuthContext, user_id: uuid.UUID, *, enabled: bool
    ) -> WorkspaceMemberView:
        """启用 / 停用成员：停用后立刻失去访问权，可随时恢复。"""
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise not_found()
            if not enabled:
                await self._guard_last_admin(session, ctx.workspace_id, member)
            member.enabled = enabled
            user = await self._users.get_by_id(session, user_id)
            view = _member_view(member, _user_view(user))
        await self._audit_member(ctx, "MEMBER_ENABLED" if enabled else "MEMBER_DISABLED", user_id)
        return view

    async def reset_member_password(
        self, ctx: AuthContext, user_id: uuid.UUID, new_password: str
    ) -> None:
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise not_found()
            # Membership creation also locks the account before inserting a membership.
            user = await self._users.get_by_id(session, user_id, for_update=True)
            if user is None:
                raise not_found()
            user.password_hash = await to_thread(hash_password, new_password)
            # 管理员重置口令后，目标账号的全部旧会话立即失效。
            await self._sessions.revoke_all(session, user_id)
        await self._audit_member(ctx, "MEMBER_PASSWORD_RESET", user_id)

    async def remove_member(self, ctx: AuthContext, user_id: uuid.UUID) -> WorkspaceMemberView:
        """移除成员 = 停用。

        一个账号只有一个工作区，真删成员会让账号无处可去、它上传的文档变成无主；
        停用既让它立刻失去访问权，又随时可以恢复。
        """
        return await self.set_member_access(ctx, user_id, enabled=False)

    async def _lock_admin_membership(self, session: AsyncSession, ctx: AuthContext) -> None:
        # Serialize membership changes before rechecking the actor and counting admins.
        if not await self._workspaces.lock_active(session, ctx.workspace_id):
            raise forbidden()
        actor = await self._members.get(session, ctx.workspace_id, ctx.actor_id)
        if actor is None or not actor.enabled or actor.role != Role.WORKSPACE_ADMIN.value:
            raise forbidden()

    async def _guard_last_admin(
        self, session: AsyncSession, workspace_id: uuid.UUID, member: WorkspaceMember
    ) -> None:
        if member.enabled and Role(member.role) == Role.WORKSPACE_ADMIN:
            count = await self._members.count_admins(session, workspace_id)
            if count <= 1:
                raise conflict("INVALID_STATE", "工作区必须至少保留一位管理员。")
