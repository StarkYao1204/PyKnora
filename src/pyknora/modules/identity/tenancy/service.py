"""角色与授权矩阵。

A 统一判定成员资格与 READ/WRITE/MANAGE；跨租户由 AuthzPort 在 resolve 阶段
拦截，本层专注成员与库授权读写，所有变更入口要求 WORKSPACE_ADMIN，并保证
工作区始终至少保留一位管理员。
"""

from __future__ import annotations

import uuid
from asyncio import to_thread
from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.common import Page
from pyknora.contracts.enums import GrantLevel, Role
from pyknora.contracts.identity import (
    AuthContext,
    AuthPrincipal,
    AuthzPort,
    KbGrantInput,
    KbGrantView,
    KnowledgeScopePort,
    MemberInput,
    RolePatch,
    UserView,
    WorkspaceView,
)
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.repository import UserRepository
from pyknora.modules.identity.tenancy.models import KbAccess, WorkspaceMember
from pyknora.modules.identity.tenancy.repository import (
    KbAccessRepository,
    MemberRepository,
    WorkspaceRepository,
)
from pyknora.modules.identity.tenancy.schemas import CreateWorkspaceUserInput, WorkspaceMemberView
from pyknora.shared.security.passwords import hash_password
from pyknora.shared.web.errors import conflict, forbidden, not_found


def _user_view(user) -> UserView:
    return UserView(user_id=user.user_id, username=user.username, display_name=user.display_name)


def _effective_can_create_kb(role: Role, flag: bool) -> bool:
    """角色约束覆盖能力标记：ADM 恒可建库、USE 恒不可、CON 取成员标记。"""
    if role == Role.WORKSPACE_ADMIN:
        return True
    if role == Role.KNOWLEDGE_USER:
        return False
    return flag


def _member_view(member: WorkspaceMember, user: UserView) -> WorkspaceMemberView:
    return WorkspaceMemberView(
        user=user,
        workspace_id=member.workspace_id,
        role=Role(member.role),
        enabled=member.enabled,
        can_create_kb=_effective_can_create_kb(Role(member.role), member.can_create_kb),
        created_at=member.created_at,
    )


class TenancyService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        authz: AuthzPort,
        kb_scope: KnowledgeScopePort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._authz = authz
        self._kb_scope = kb_scope
        self._workspaces = WorkspaceRepository()
        self._members = MemberRepository()
        self._grants = KbAccessRepository()
        self._users = UserRepository()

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

    async def list_workspaces(
        self, principal: AuthPrincipal, limit: int, cursor: str | None
    ) -> Page[WorkspaceView]:
        async with self._tx() as session:
            rows, next_cursor = await self._workspaces.list_by_member_page(
                session, principal.user_id, limit, cursor
            )
        items = [
            WorkspaceView(
                workspace_id=ws.workspace_id,
                name=ws.name,
                role=Role(member.role),
                can_create_kb=_effective_can_create_kb(Role(member.role), member.can_create_kb),
            )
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
        return WorkspaceView(
            workspace_id=ws.workspace_id,
            name=ws.name,
            role=Role(member.role),
            can_create_kb=_effective_can_create_kb(Role(member.role), member.can_create_kb),
        )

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

    async def add_member(self, ctx: AuthContext, input: MemberInput) -> WorkspaceMemberView:
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            user = await self._users.get_by_id(session, input.user_id, for_update=True)
            if user is None:
                raise not_found("该账号不存在。")
            existing = await self._members.get(session, ctx.workspace_id, input.user_id)
            if existing is not None:
                raise conflict("INVALID_STATE", "该用户已是工作区成员。")
            flag = input.can_create_kb if input.can_create_kb is not None else False
            member = WorkspaceMember(
                workspace_id=ctx.workspace_id,
                user_id=input.user_id,
                role=input.role.value,
                can_create_kb=_effective_can_create_kb(input.role, flag),
            )
            await self._members.add(session, member)
        return _member_view(member, _user_view(user))

    async def create_workspace_user(
        self, ctx: AuthContext, body: CreateWorkspaceUserInput
    ) -> WorkspaceMemberView:
        self._require_admin(ctx)
        password_hash = await to_thread(hash_password, body.password.get_secret_value())
        user = User(
            user_id=uuid.uuid4(),
            username=body.username,
            display_name=body.display_name or body.username,
            password_hash=password_hash,
        )
        try:
            async with self._tx() as session:
                await self._lock_admin_membership(session, ctx)
                if await self._users.get_by_username(session, body.username) is not None:
                    raise conflict("INVALID_STATE", "该用户名已被使用。")
                await self._users.add(session, user)
                member = WorkspaceMember(
                    workspace_id=ctx.workspace_id,
                    user_id=user.user_id,
                    role=body.role.value,
                    can_create_kb=_effective_can_create_kb(body.role, False),
                )
                await self._members.add(session, member)
                return _member_view(member, _user_view(user))
        except IntegrityError:
            # Another workspace can claim the same username before this transaction inserts it.
            async with self._tx() as session:
                if await self._users.get_by_username(session, body.username) is not None:
                    raise conflict("INVALID_STATE", "该用户名已被使用。") from None
            raise

    async def patch_member(
        self, ctx: AuthContext, user_id: uuid.UUID, patch: RolePatch
    ) -> WorkspaceMemberView:
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise not_found()
            user = await self._users.get_by_id(session, user_id)
            if patch.role is not None and patch.role != Role(member.role):
                await self._guard_last_admin(session, ctx.workspace_id, member)
                member.role = patch.role.value
                member.can_create_kb = _effective_can_create_kb(patch.role, member.can_create_kb)
            if patch.can_create_kb is not None:
                member.can_create_kb = _effective_can_create_kb(
                    Role(member.role), patch.can_create_kb
                )
            await session.flush()
        return _member_view(member, _user_view(user))

    async def set_member_access(
        self, ctx: AuthContext, user_id: uuid.UUID, *, enabled: bool
    ) -> WorkspaceMemberView:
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
            return _member_view(member, _user_view(user))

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
            if await self._members.has_other_workspace(session, ctx.workspace_id, user_id):
                raise forbidden()
            user.password_hash = await to_thread(hash_password, new_password)

    async def remove_member(self, ctx: AuthContext, user_id: uuid.UUID) -> None:
        self._require_admin(ctx)
        async with self._tx() as session:
            await self._lock_admin_membership(session, ctx)
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise not_found()
            await self._guard_last_admin(session, ctx.workspace_id, member)
            await self._members.delete(session, member)
            await self._grants.delete_for_user(session, ctx.workspace_id, user_id)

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

    async def list_grants(
        self, ctx: AuthContext, kb_id: uuid.UUID, limit: int, cursor: str | None
    ) -> Page[KbGrantView]:
        self._require_admin(ctx)
        async with self._tx() as session:
            rows, next_cursor = await self._grants.list_page(
                session, ctx.workspace_id, kb_id, limit, cursor
            )
        items = [
            KbGrantView(
                workspace_id=g.workspace_id,
                kb_id=g.kb_id,
                user_id=g.user_id,
                level=GrantLevel(g.level),
            )
            for g in rows
        ]
        return Page(items=items, next_cursor=next_cursor)

    async def put_grant(
        self,
        ctx: AuthContext,
        kb_id: uuid.UUID,
        user_id: uuid.UUID,
        input: KbGrantInput,
    ) -> KbGrantView:
        self._require_admin(ctx)
        await self._assert_kb_in_scope(ctx.workspace_id, kb_id)
        async with self._tx() as session:
            member = await self._members.get(session, ctx.workspace_id, user_id)
            if member is None:
                raise conflict("INVALID_STATE", "授权对象须是本工作区成员。")
            grant = await self._grants.get(session, ctx.workspace_id, kb_id, user_id)
            if grant is None:
                grant = KbAccess(
                    workspace_id=ctx.workspace_id,
                    kb_id=kb_id,
                    user_id=user_id,
                    level=input.level.value,
                )
                await self._grants.add(session, grant)
            else:
                grant.level = input.level.value
                await session.flush()
        return KbGrantView(
            workspace_id=ctx.workspace_id,
            kb_id=kb_id,
            user_id=user_id,
            level=input.level,
        )

    async def delete_grant(self, ctx: AuthContext, kb_id: uuid.UUID, user_id: uuid.UUID) -> None:
        self._require_admin(ctx)
        async with self._tx() as session:
            grant = await self._grants.get(session, ctx.workspace_id, kb_id, user_id)
            if grant is None:
                raise not_found()
            await self._grants.delete(session, grant)

    async def _assert_kb_in_scope(self, workspace_id: uuid.UUID, kb_id: uuid.UUID) -> None:
        # 未接入 KnowledgeScopePort 时信任传入 kb_id；B 就绪后注入真实端口校验库归属。
        if self._kb_scope is None:
            return
        active = await self._kb_scope.find_active_kbs(workspace_id, [kb_id])
        if kb_id not in active:
            raise not_found()
