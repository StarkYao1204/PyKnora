"""AuthzPort 实现：身份解析、库级权限与跨工作区隔离。

权限模型是「管理员 / 用户」两角色 + 文档归属：
- 管理员在工作区内拥有 MANAGE；
- 用户拥有 READ / WRITE——但只能作用在自己上传的文档上，文档归属由各模块在读取时过滤；
  MANAGE（建库、改库、删库、代次运维等）仅管理员。
库级授权表已下线。库必须存在且未删除：
- 库属于别的工作区 → 403（跨工作区）；
- 库不存在或已删除 → 404（与「同工作区资源缺失」一致）。
对别的工作区本身一律 403，不泄露资源存在性。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import NoReturn

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ActorType, AuditOutcome, GrantLevel, Role, UserStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    KnowledgeScopePort,
)
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.identity.accounts.models import AuthSession, User
from pyknora.modules.identity.accounts.repository import session_is_active, utc_now
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.shared.db.transaction import Transaction
from pyknora.shared.web.errors import forbidden, not_found

_LEVEL_RANK = {GrantLevel.READ: 1, GrantLevel.WRITE: 2, GrantLevel.MANAGE: 3}


def _satisfies(granted: GrantLevel, required: GrantLevel) -> bool:
    """MANAGE ⊇ WRITE ⊇ READ 的包含关系比较。"""
    return _LEVEL_RANK[granted] >= _LEVEL_RANK[required]


def level_of(role: Role) -> GrantLevel:
    """角色在工作区内的库级权限：管理员 MANAGE，用户 WRITE（含 READ）。"""
    return GrantLevel.MANAGE if role == Role.WORKSPACE_ADMIN else GrantLevel.WRITE


async def _require_enabled_member(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceMember:
    """成员必须存在且启用，账号必须已激活（待审核 / 被拒绝 / 被停用的账号一律 403）。"""
    member = await session.get(WorkspaceMember, (workspace_id, user_id), populate_existing=True)
    if member is None or not member.enabled:
        raise forbidden()
    user = await session.get(User, user_id, populate_existing=True)
    if user is None or user.status != UserStatus.ACTIVE.value:
        raise forbidden()
    return member


class AuthzAdapter:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        *,
        kb_scope: KnowledgeScopePort | None = None,
        audit: AuditPort | None = None,
    ) -> None:
        self._session_factory = session_factory
        # 库存在性校验端口；由装配层注入 knowledge 模块的实现。
        self._kb_scope = kb_scope
        # 越权拒绝审计（旁路，未注入时跳过）。
        self._audit = audit

    async def _audit_denied(
        self, ctx: AuthContext, exc: DomainError, kb_ids: Sequence[uuid.UUID] = ()
    ) -> None:
        if self._audit is None:
            return
        # DomainError.code 可能是 ErrorCode 枚举，也可能是纯字符串（通用 403/404）。
        raw_code = exc.code
        reason = getattr(raw_code, "value", str(raw_code))
        try:
            await self._audit.record(
                ctx,
                "ACCESS_DENIED",
                AuditOutcome.DENIED,
                target_type="KNOWLEDGE_BASE",
                target_id=kb_ids[0] if len(kb_ids) == 1 else None,
                reason_code=reason,
            )
        except Exception:  # noqa: BLE001 - 审计是旁路
            pass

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
            try:
                if ctx.actor_type == ActorType.USER:
                    member = await _require_enabled_member(session, ctx.workspace_id, ctx.actor_id)
                    ctx = ctx.model_copy(update={"role": Role(member.role)})
                await self._require_in_session(session, ctx, kb_ids, action, tx=None)
            except DomainError as exc:
                await self._audit_denied(ctx, exc, kb_ids)
                raise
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
            await self._require_in_session(session, ctx, kb_ids, action, tx=tx)
            return AuthorizedScope(context=ctx, kb_ids=list(kb_ids), action=action)

    async def _require_in_session(
        self,
        session: AsyncSession,
        ctx: AuthContext,
        kb_ids: Sequence[uuid.UUID],
        action: GrantLevel,
        *,
        tx: Transaction | AsyncConnection | None,
    ) -> None:
        if ctx.actor_type == ActorType.SERVICE:
            # Worker / 运维上下文：不经过成员与库校验（由调用方保证来源可信）。
            return
        if kb_ids and self._kb_scope is not None:
            wanted = list(dict.fromkeys(kb_ids))
            access = await self._kb_scope.find_kb_access(wanted, tx)
            missing = [kb_id for kb_id in wanted if kb_id not in access]
            if missing:
                await self._reject_kbs_outside_workspace(missing, tx)
            if any(item.workspace_id != ctx.workspace_id for item in access.values()):
                raise forbidden()
            if not ctx.is_admin:
                # 普通用户只能访问自己的个人知识库；同工作区他人库按不存在处理。
                if any(item.owner_user_id != ctx.actor_id for item in access.values()):
                    raise not_found("知识库不存在。")
        granted = level_of(ctx.role) if ctx.role is not None else None
        if granted is None or not _satisfies(granted, action):
            raise forbidden()

    async def _reject_kbs_outside_workspace(
        self, kb_ids: Sequence[uuid.UUID], tx: Transaction | AsyncConnection | None
    ) -> NoReturn:
        """不在当前工作区的库：属于别的工作区 → 403（跨工作区）；不存在或已删除 → 404。"""
        owners = await self._kb_scope.find_kb_workspaces(kb_ids, tx)
        if owners:
            raise forbidden()
        raise not_found("知识库不存在。")

    async def require_can_create_knowledge_base(
        self, ctx: AuthContext, tx: Transaction | None = None
    ) -> None:
        """建库仅管理员；以库里的成员记录为准（零信任），不依赖请求里可被伪造的角色。"""
        async with self._session(tx) as session:
            try:
                member = await _require_enabled_member(session, ctx.workspace_id, ctx.actor_id)
                if Role(member.role) != Role.WORKSPACE_ADMIN:
                    raise forbidden()
            except DomainError as exc:
                await self._audit_denied(ctx, exc)
                raise
