"""登录、登出、会话生命周期。

会话建立、解析与注销；CSRF 签发与 Cookie 落点属 HTTP 关注点，在 api 层完成。
"""

from __future__ import annotations

import secrets
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from pyknora.contracts.identity import AuthPrincipal, UserView
from pyknora.modules.identity.accounts.models import AuthSession
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.repository import (
    AuthSessionRepository,
    UserRepository,
    hash_session_token,
    session_is_active,
    utc_now,
)
from pyknora.shared.security.passwords import verify_password
from pyknora.shared.web.errors import invalid_credentials, session_required


@dataclass(frozen=True)
class LoginResult:
    session_token: str
    expires_at: datetime
    user: UserView


class IdentityService:
    def __init__(
        self,
        session_factory: sessionmaker[AsyncSession],
        session_ttl_seconds: int = 86400,
        rate_limiter: LoginRateLimiter | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._session_ttl = session_ttl_seconds
        self._users = UserRepository()
        self._sessions = AuthSessionRepository()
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

    async def login(
        self, username: str, password: str, client_ip: str | None = None
    ) -> LoginResult:
        key = client_ip or "__unknown__"
        self._rate_limiter.check(key)
        async with self._tx() as session:
            user = await self._users.get_by_username(session, username)
            if user is None or not verify_password(password, user.password_hash):
                self._rate_limiter.record_failure(key)
                raise invalid_credentials()
            token = secrets.token_urlsafe(32)
            auth_session = AuthSession(
                auth_session_id=uuid.uuid4(),
                user_id=user.user_id,
                token_hash=hash_session_token(token),
                expires_at=utc_now() + timedelta(seconds=self._session_ttl),
            )
            await self._sessions.add(session, auth_session)
        self._rate_limiter.reset(key)
        return LoginResult(
            session_token=token,
            expires_at=auth_session.expires_at,
            user=UserView(
                user_id=user.user_id,
                username=user.username,
                display_name=user.display_name,
            ),
        )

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
