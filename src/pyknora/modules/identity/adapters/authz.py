"""AuthzPort 实现：身份解析、库级授权与跨租户隔离。

角色与库级授权判定见 02 §2.1 / 架构 §9.1：ADM 管理本租户（库级默认 MANAGE）；
CON 按 kb_access 授权；USE 上限 READ 且须有库授权。跨租户一律 403，不泄露
资源存在性。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ActorType, GrantLevel, Role
from pyknora.contracts.identity import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    KbGrantView,
)
from pyknora.modules.identity.accounts.models import AuthSession
from pyknora.modules.identity.accounts.repository import session_is_active, utc_now
from pyknora.modules.identity.tenancy.models import KbAccess, Workspace, WorkspaceMember
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.web.errors import forbidden

_LEVEL_RANK = {GrantLevel.READ: 1, GrantLevel.WRITE: 2, GrantLevel.MANAGE: 3}


def _satisfies(granted: GrantLevel, required: GrantLevel) -> bool:
    """MANAGE ⊇ WRITE ⊇ READ 的包含关系比较。"""
    return _LEVEL_RANK[granted] >= _LEVEL_RANK[required]


def _effective_level(role: Role, grant: KbAccess | None) -> GrantLevel | None:
    """按角色与库授权推导有效权限；未授权返回 None。"""
    if role == Role.WORKSPACE_ADMIN:
        return GrantLevel.MANAGE
    if grant is None:
        return None
    granted = GrantLevel(grant.level)
    if role == Role.KNOWLEDGE_USER:
        # USE 上限 READ：授权至少 READ 时，有效权限封顶为 READ
        return GrantLevel.READ if _satisfies(granted, GrantLevel.READ) else None
    return granted


async def _require_enabled_member(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceMember:
    member = await session.get(WorkspaceMember, (workspace_id, user_id), populate_existing=True)
    if member is None or not member.enabled:
        raise forbidden()
    return member


class AuthzAdapter:
    def __init__(self, session_factory: sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def _session(
        self, tx: Transaction | AsyncConnection | None
    ) -> AsyncIterator[AsyncSession]:
        """tx 传入时复用外层事务；否则自开会话并负责提交/回滚/关闭。"""
        if isinstance(tx, AsyncConnection):
            async with AsyncSession(bind=tx, join_transaction_mode="rollback_only") as session:
                yield session
        elif tx is not None:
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

    async def resolve(
        self, principal: AuthPrincipal, workspace_id: uuid.UUID, request_id: uuid.UUID
    ) -> AuthContext:
        async with self._session_factory() as session:
            if principal.auth_session_id is not None:
                auth_session = await session.get(AuthSession, principal.auth_session_id)
                if (
                    auth_session is None
                    or auth_session.user_id != principal.user_id
                    or not session_is_active(auth_session, utc_now())
                ):
                    raise forbidden()
            workspace = await session.get(Workspace, workspace_id)
            if workspace is None or workspace.deleted_at is not None:
                raise forbidden()
            member = await _require_enabled_member(session, workspace_id, principal.user_id)
            return AuthContext(
                request_id=request_id,
                actor_type=ActorType.USER,
                actor_id=principal.user_id,
                workspace_id=workspace_id,
                role=Role(member.role),
                auth_session_id=principal.auth_session_id,
            )

    async def require_kbs(
        self, ctx: AuthContext, kb_ids: Sequence[uuid.UUID], action: GrantLevel
    ) -> AuthorizedScope:
        async with self._session_factory() as session:
            if ctx.actor_type == ActorType.USER:
                member = await _require_enabled_member(session, ctx.workspace_id, ctx.actor_id)
                ctx = ctx.model_copy(update={"role": Role(member.role)})
            await self._require_in_session(session, ctx, kb_ids, action)
            return AuthorizedScope(context=ctx, kb_ids=list(kb_ids), action=action)

    async def recheck_actor(
        self,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
        tx: Transaction | AsyncConnection | None = None,
    ) -> AuthorizedScope:
        async with self._session(tx) as session:
            member = await _require_enabled_member(session, workspace_id, user_id)
            ctx = AuthContext(
                request_id=uuid.uuid4(),
                actor_type=ActorType.USER,
                actor_id=user_id,
                workspace_id=workspace_id,
                role=Role(member.role),
                auth_session_id=None,
            )
            await self._require_in_session(session, ctx, kb_ids, action)
            return AuthorizedScope(context=ctx, kb_ids=list(kb_ids), action=action)

    async def _require_in_session(
        self,
        session: AsyncSession,
        ctx: AuthContext,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
    ) -> None:
        for kb_id in kb_ids:
            grant = None
            if ctx.role != Role.WORKSPACE_ADMIN:
                grant = await session.get(KbAccess, (ctx.workspace_id, kb_id, ctx.actor_id))
            effective = _effective_level(ctx.role, grant)
            if effective is None or not _satisfies(effective, action):
                raise forbidden()

    async def grant_creator(
        self, ctx: AuthContext, kb_id: uuid.UUID, tx: Transaction | None = None
    ) -> KbGrantView:
        async with self._session(tx) as session:
            grant = KbAccess(
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                user_id=ctx.actor_id,
                level=GrantLevel.MANAGE.value,
            )
            session.add(grant)
            await session.flush()
            return KbGrantView(
                workspace_id=ctx.workspace_id,
                kb_id=kb_id,
                user_id=ctx.actor_id,
                level=GrantLevel.MANAGE,
            )

    async def require_can_create_knowledge_base(
        self, ctx: AuthContext, tx: Transaction | None = None
    ) -> None:
        """建库权限校验：ADM 恒可；CON 须持 can_create_kb 标记；USE 不可。

        以 DB 成员记录为准（零信任），不依赖 ctx.role 之外可被伪造的输入。
        """
        async with self._session(tx) as session:
            member = await _require_enabled_member(session, ctx.workspace_id, ctx.actor_id)
            role = Role(member.role)
            allowed = role == Role.WORKSPACE_ADMIN or (
                role == Role.CONTRIBUTOR and member.can_create_kb
            )
            if not allowed:
                raise forbidden()
