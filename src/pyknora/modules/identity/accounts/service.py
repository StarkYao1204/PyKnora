"""登录、登出、会话生命周期。

- 登录限流两个维度：来源地址桶 + 账号桶，任一被锁即 429；成功时两个桶都清零。
  账号桶在校验口令之前就建立，所以不知道口令的人连续试错同样会锁定该账号——
  这是「按账号限流」的固有代价。
- 账号状态只在口令校验通过之后才判断：待审核返回 403 ACCOUNT_PENDING，
  被拒绝返回 403 ACCOUNT_REJECTED；不知道口令的人只会看到 401。
会话建立、解析与注销；CSRF 签发与 Cookie 落点属 HTTP 关注点，在 api 层完成。
"""

from __future__ import annotations

import logging
import secrets
import uuid
from asyncio import to_thread
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.enums import ActorType, AuditOutcome, UserStatus
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext, AuthPrincipal, UserView
from pyknora.contracts.runtime import AuditPort
from pyknora.modules.identity.accounts.models import AuthSession, LoginRateBucket, User
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.repository import (
    AuthSessionRepository,
    UserRepository,
    hash_session_token,
    normalize_username,
    session_is_active,
    utc_now,
)
from pyknora.modules.identity.tenancy.models import WorkspaceMember
from pyknora.shared.security.passwords import hash_password, verify_password
from pyknora.shared.web.errors import invalid_credentials, session_required

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginResult:
    session_token: str
    expires_at: datetime
    user: UserView


def account_pending() -> DomainError:
    return DomainError(ErrorCode.ACCOUNT_PENDING, "账号正在等待管理员审核，审核通过后才能登录。")


def account_rejected() -> DomainError:
    return DomainError(ErrorCode.ACCOUNT_REJECTED, "注册未通过审核，可以重新提交注册。")


def account_disabled() -> DomainError:
    return DomainError(ErrorCode.ACCOUNT_DISABLED, "账号已被停用，请联系工作区管理员。")


class IdentityService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        session_ttl_seconds: int = 86400,
        rate_limiter: LoginRateLimiter | None = None,
        audit: AuditPort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._session_ttl = session_ttl_seconds
        self._users = UserRepository()
        self._sessions = AuthSessionRepository()
        self._rate_limiter = rate_limiter or LoginRateLimiter()
        # 审计是旁路：未注入时（单测 / 脚本）静默跳过。
        self._audit = audit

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

    async def resolve_session(self, token: str | None) -> AuthPrincipal | None:
        """校验会话令牌，有效返回 principal，否则 None。"""
        if not token:
            return None
        token_hash = hash_session_token(token)
        async with self._tx() as session:
            row = await self._sessions.get_by_token_hash(session, token_hash)
        if row is None or not session_is_active(row, utc_now()):
            return None
        return AuthPrincipal(user_id=row.user_id, auth_session_id=row.auth_session_id)

    async def issue_session(self, session: AsyncSession, user: User) -> LoginResult:
        """为已通过校验的账号建立服务端会话（登录与验证码注册管理员共用）。"""
        token = secrets.token_urlsafe(32)
        auth_session = AuthSession(
            auth_session_id=uuid.uuid4(),
            user_id=user.user_id,
            token_hash=hash_session_token(token),
            expires_at=utc_now() + timedelta(seconds=self._session_ttl),
        )
        await self._sessions.add(session, auth_session)
        return LoginResult(
            session_token=token,
            expires_at=auth_session.expires_at,
            user=UserView(
                user_id=user.user_id, username=user.username, display_name=user.display_name
            ),
        )

    @staticmethod
    def _bucket_keys(username: str, client_ip: str | None) -> tuple[str, str]:
        """两个限流键：来源地址、账号。加锁顺序固定为先地址后账号，避免相互等待。"""
        return f"ip:{client_ip or '__unknown__'}", f"user:{normalize_username(username)}"

    async def login(
        self, username: str, password: str, client_ip: str | None = None
    ) -> LoginResult:
        ip_key, account_key = self._bucket_keys(username, client_ip)
        user: User | None = None
        failure: DomainError | None = None
        result: LoginResult | None = None
        try:
            async with self._tx() as session:
                # 先读用户（不加锁）：限流命中时才能把审计事件归到其工作区。
                user = await self._users.get_by_username(session, username)
                ip_bucket = await self._rate_limiter.acquire(session, ip_key)
                account_bucket = await self._rate_limiter.acquire(session, account_key)
                if user is not None and await to_thread(
                    verify_password, password, user.password_hash
                ):
                    # 口令正确之后才区分账号状态；失败桶不记状态类拒绝。
                    if user.status == UserStatus.PENDING.value:
                        failure = account_pending()
                    elif user.status != UserStatus.ACTIVE.value:
                        failure = account_rejected()
                    elif not await self._member_enabled(session, user.user_id):
                        # 停用成员不允许登录；不记失败桶，避免把状态拒绝当成撞库。
                        failure = account_disabled()
                    else:
                        result = await self.issue_session(session, user)
                        await session.delete(ip_bucket)
                        await session.delete(account_bucket)
                else:
                    await self._rate_limiter.record_failure(session, ip_bucket)
                    await self._rate_limiter.record_failure(session, account_bucket)
                    failure = invalid_credentials()
        except DomainError as exc:
            # 限流命中在事务内抛出（失败桶已由前序请求提交）；审计后原样抛出。
            await self._audit_login(user, outcome=None, failure=exc.code)
            raise
        if failure is not None:
            await self._audit_login(user, outcome=None, failure=failure.code)
            raise failure
        assert result is not None
        await self._audit_login(user, outcome=AuditOutcome.SUCCESS)
        return result

    @staticmethod
    async def _member_enabled(session: AsyncSession, user_id: uuid.UUID) -> bool:
        """账号必须是某个工作区里启用的成员，否则视为停用。"""
        member = (
            (
                await session.execute(
                    select(WorkspaceMember).where(WorkspaceMember.user_id == user_id)
                )
            )
            .scalars()
            .first()
        )
        return member is not None and member.enabled

    def _audit_action_for(self, code: ErrorCode) -> tuple[str, str]:
        """登录失败原因 → 审计动作与原因码。"""
        if code is ErrorCode.RATE_LIMITED:
            return "LOGIN_RATE_LIMITED", "RATE_LIMITED"
        if code is ErrorCode.ACCOUNT_PENDING:
            return "LOGIN_FAILED", "ACCOUNT_PENDING"
        if code is ErrorCode.ACCOUNT_REJECTED:
            return "LOGIN_FAILED", "ACCOUNT_REJECTED"
        if code is ErrorCode.ACCOUNT_DISABLED:
            return "LOGIN_FAILED", "ACCOUNT_DISABLED"
        return "LOGIN_FAILED", "INVALID_CREDENTIALS"

    async def _audit_login(
        self,
        user: User | None,
        *,
        outcome: AuditOutcome | None,
        failure: ErrorCode | None = None,
    ) -> None:
        """登录审计：审计失败绝不影响登录；找不到归属工作区时只记应用日志。"""
        if self._audit is None:
            return
        if user is None:
            return
        action, reason = (
            ("LOGIN_SUCCEEDED", None) if failure is None else self._audit_action_for(failure)
        )
        try:
            async with self._session_factory() as session:
                workspace_id = await session.scalar(
                    select(WorkspaceMember.workspace_id).where(
                        WorkspaceMember.user_id == user.user_id
                    )
                )
            if workspace_id is None:
                logger.info("登录审计跳过：账号 %s 尚未归属任何工作区", user.user_id)
                return
            ctx = AuthContext(
                request_id=uuid.uuid4(),
                actor_type=ActorType.USER,
                actor_id=user.user_id,
                workspace_id=workspace_id,
            )
            await self._audit.record(
                ctx,
                action,
                outcome or AuditOutcome.DENIED,
                target_type="USER",
                target_id=user.user_id,
                reason_code=reason,
            )
        except Exception:  # noqa: BLE001 - 审计是旁路
            logger.warning("登录审计写入失败：user=%s", user.user_id, exc_info=True)

    async def change_password(
        self,
        user_id: uuid.UUID,
        current_password: str,
        new_password: str,
        auth_session_id: uuid.UUID | None = None,
    ) -> None:
        async with self._tx() as session:
            user = await self._users.get_by_id(session, user_id, for_update=True)
            if user is None:
                raise session_required()
            if not await to_thread(verify_password, current_password, user.password_hash):
                raise invalid_credentials("当前密码不正确。")
            user.password_hash = await to_thread(hash_password, new_password)
            # 改密后撤销该账号其他会话；当前会话保留，避免刚改完就被登出。
            await self._sessions.revoke_all(session, user_id, keep_auth_session_id=auth_session_id)

    async def logout(self, token: str | None) -> None:
        """注销服务端会话；无令牌或已注销时幂等返回。"""
        if not token:
            return
        token_hash = hash_session_token(token)
        async with self._tx() as session:
            row = await self._sessions.get_by_token_hash(session, token_hash)
            if row is not None and row.revoked_at is None:
                row.revoked_at = utc_now()
                await session.flush()

    async def get_user(self, token: str | None) -> UserView:
        principal = await self.resolve_session(token)
        if principal is None:
            raise session_required()
        async with self._tx() as session:
            user = await self._users.get_by_id(session, principal.user_id)
        if user is None:
            raise session_required()
        return UserView(
            user_id=user.user_id, username=user.username, display_name=user.display_name
        )


__all__ = [
    "IdentityService",
    "LoginResult",
    "LoginRateBucket",
    "account_pending",
    "account_rejected",
]
