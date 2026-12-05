"""自助注册、验证码建管理员与管理员审核。

- 自助注册：账号置 PENDING；被拒绝过的可重新提交（重置口令与显示名，回到待审核）。
  用户名已被激活账号占用、或正等待审核时，返回 409。
- 验证码建管理员：部署级验证码（ADMIN_REGISTER_CODE）正确时，新建工作区 + 已激活账号 +
  管理员成员，并直接登录。验证码未配置时接口直接拒绝——「没配验证码」不能等于「谁都能当管理员」。
- 审核：任意工作区的管理员都能看到待审账号；通过即成为审核人所在工作区的用户，
  这也是「一个账号只属于一个工作区」的来源。
"""

from __future__ import annotations

import hmac
import uuid
from asyncio import to_thread
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import Role, UserStatus
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import (
    AuthContext,
    RegistrationReviewView,
    RegistrationView,
)
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.repository import UserRepository, normalize_username
from pyknora.modules.identity.accounts.service import IdentityService, LoginResult
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.repository import MemberRepository, WorkspaceRepository
from pyknora.shared.security.passwords import hash_password
from pyknora.shared.web.errors import conflict, forbidden, invalid_state, not_found


def _username_taken(message: str) -> DomainError:
    return conflict("USERNAME_TAKEN", message)


def _review_view(user: User) -> RegistrationReviewView:
    return RegistrationReviewView(
        user_id=user.user_id,
        username=user.username,
        display_name=user.display_name,
        status=UserStatus(user.status),
        created_at=user.created_at,
        review_reason=user.review_reason,
    )


class RegistrationService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        identity: IdentityService,
        rate_limiter: LoginRateLimiter | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._identity = identity
        self._users = UserRepository()
        self._members = MemberRepository()
        self._workspaces = WorkspaceRepository()
        # 注册接口没有「失败」概念：每次调用都记一次，超过阈值即冷却。
        self._rate_limiter = rate_limiter or LoginRateLimiter()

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

    async def _consume_throttle(self, key: str) -> None:
        """在独立事务中记一次尝试并立即提交。

        业务事务随后的 409/403/验证码错误回滚不能抹掉这次计数，
        否则限流会被业务失败绕过。
        """
        async with self._tx() as session:
            bucket = await self._rate_limiter.acquire(session, key)
            await self._rate_limiter.record_failure(session, bucket)

    async def register(
        self,
        *,
        username: str,
        password: str,
        display_name: str | None = None,
        client_ip: str | None = None,
    ) -> RegistrationView:
        """自助注册：新账号等待审核；被拒绝过的账号可重新提交。"""
        await self._consume_throttle(f"register:{client_ip or '__unknown__'}")
        password_hash = await to_thread(hash_password, password)
        name = normalize_username(username)
        try:
            async with self._tx() as session:
                existing = await self._users.get_by_username(session, name, for_update=True)
                if existing is not None:
                    if existing.status == UserStatus.PENDING.value:
                        raise _username_taken("该用户名正在等待审核。")
                    if existing.status == UserStatus.ACTIVE.value:
                        raise _username_taken("该用户名已被使用。")
                    # 被拒绝过：允许重新提交，回到待审核。
                    existing.password_hash = password_hash
                    existing.display_name = display_name or existing.display_name
                    existing.status = UserStatus.PENDING.value
                    existing.reviewed_by = None
                    existing.reviewed_at = None
                    existing.review_reason = None
                    await session.flush()
                    user = existing
                else:
                    user = User(
                        user_id=uuid.uuid4(),
                        username=name,
                        display_name=display_name or name,
                        password_hash=password_hash,
                        status=UserStatus.PENDING.value,
                    )
                    await self._users.add(session, user)
                return RegistrationView(
                    user_id=user.user_id, username=user.username, status=UserStatus.PENDING
                )
        except IntegrityError:
            # 两个请求同时注册同一个用户名：数据库唯一约束兜底。
            raise _username_taken("该用户名已被使用。") from None

    async def register_admin(
        self,
        *,
        username: str,
        password: str,
        workspace_name: str,
        admin_code: str,
        expected_code: str,
        display_name: str | None = None,
        client_ip: str | None = None,
    ) -> LoginResult:
        """验证码建管理员：新建工作区，自己成为它的管理员，并直接登录。"""
        if not expected_code:
            raise forbidden("未配置管理员验证码：请在部署配置里设置 ADMIN_REGISTER_CODE。")
        # 先限流再比对，避免对验证码进行在线穷举；计数独立提交，业务失败不抹除。
        await self._consume_throttle(f"register-admin:{client_ip or '__unknown__'}")
        async with self._tx() as session:
            # 按字节比较：compare_digest 遇到含非 ASCII 字符的 str 会抛 TypeError（变成 500）。
            if not hmac.compare_digest(admin_code.encode("utf-8"), expected_code.encode("utf-8")):
                raise DomainError(ErrorCode.ADMIN_CODE_INVALID, "管理员验证码不正确。")
            name = normalize_username(username)
            if await self._users.get_by_username(session, name) is not None:
                raise _username_taken("该用户名已被使用。")
            user = User(
                user_id=uuid.uuid4(),
                username=name,
                display_name=display_name or name,
                password_hash=await to_thread(hash_password, password),
                status=UserStatus.ACTIVE.value,
            )
            await self._users.add(session, user)
            workspace = Workspace(workspace_id=uuid.uuid4(), name=workspace_name)
            await self._workspaces.add(session, workspace)
            session.add(
                WorkspaceMember(
                    workspace_id=workspace.workspace_id,
                    user_id=user.user_id,
                    role=Role.WORKSPACE_ADMIN.value,
                )
            )
            await session.flush()
            return await self._identity.issue_session(session, user)

    async def list_by_status(
        self, ctx: AuthContext, status: UserStatus
    ) -> list[RegistrationReviewView]:
        """管理员查看某一状态的账号（通常是待审核）。"""
        self._require_admin(ctx)
        async with self._tx() as session:
            users = await self._users.list_by_status(session, status)
        return [_review_view(user) for user in users]

    async def approve(self, ctx: AuthContext, user_id: uuid.UUID) -> RegistrationReviewView:
        """通过审核：账号激活，并成为审核人所在工作区的用户。"""
        async with self._tx() as session:
            await self._lock_admin(session, ctx)
            user = await self._users.get_by_id(session, user_id, for_update=True)
            if user is None:
                raise not_found("账号不存在。")
            if user.status != UserStatus.PENDING.value:
                raise invalid_state("该账号不在待审核状态。")
            if await self._membership_of(session, user_id) is not None:
                raise invalid_state("该账号已经加入了某个工作区。")
            user.status = UserStatus.ACTIVE.value
            user.reviewed_by = ctx.actor_id
            user.reviewed_at = datetime.now(UTC)
            user.review_reason = None
            session.add(
                WorkspaceMember(
                    workspace_id=ctx.workspace_id, user_id=user_id, role=Role.USER.value
                )
            )
            await session.flush()
            return _review_view(user)

    async def reject(
        self, ctx: AuthContext, user_id: uuid.UUID, reason: str
    ) -> RegistrationReviewView:
        """拒绝审核：账号置 REJECTED 并记录原因；对方可以重新提交注册。"""
        async with self._tx() as session:
            await self._lock_admin(session, ctx)
            user = await self._users.get_by_id(session, user_id, for_update=True)
            if user is None:
                raise not_found("账号不存在。")
            if user.status != UserStatus.PENDING.value:
                raise invalid_state("该账号不在待审核状态。")
            user.status = UserStatus.REJECTED.value
            user.reviewed_by = ctx.actor_id
            user.reviewed_at = datetime.now(UTC)
            user.review_reason = reason
            await session.flush()
            return _review_view(user)

    @staticmethod
    def _require_admin(ctx: AuthContext) -> None:
        if not ctx.is_admin:
            raise forbidden()

    async def _lock_admin(self, session: AsyncSession, ctx: AuthContext) -> None:
        """与成员变更同样的串行化：锁工作区行，再零信任复核操作者仍是启用的管理员。"""
        if not await self._workspaces.lock_active(session, ctx.workspace_id):
            raise forbidden()
        actor = await self._members.get(session, ctx.workspace_id, ctx.actor_id)
        if actor is None or not actor.enabled or actor.role != Role.WORKSPACE_ADMIN.value:
            raise forbidden()

    @staticmethod
    async def _membership_of(session: AsyncSession, user_id: uuid.UUID) -> WorkspaceMember | None:
        return (
            (
                await session.execute(
                    select(WorkspaceMember).where(WorkspaceMember.user_id == user_id)
                )
            )
            .scalars()
            .first()
        )
