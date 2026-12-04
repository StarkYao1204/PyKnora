"""users / auth_sessions 读写与会话令牌摘要。

会话令牌只在 Cookie 存原始值，库中存 SHA-256 摘要（token_hash 列 64 宽）。
角色随请求重查，不落在会话行里，见 models.AuthSession。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.contracts.enums import UserStatus
from pyknora.modules.identity.accounts.models import AuthSession, User


def hash_session_token(token: str) -> str:
    """会话令牌 SHA-256 十六进制摘要（64 字符，匹配 token_hash 列宽）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_username(username: str) -> str:
    """规范化用户名键：去除首尾空白并小写（规范唯一）。"""
    return username.strip().lower()


def as_utc(value: datetime) -> datetime:
    """DB 读回时间统一为 aware UTC（SQLite 无时区时按 UTC 补齐）。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def utc_now() -> datetime:
    return datetime.now(UTC)


def session_is_active(auth_session: AuthSession, now: datetime) -> bool:
    """会话有效：未注销且未过期。"""
    return auth_session.revoked_at is None and as_utc(auth_session.expires_at) > now


class UserRepository:
    async def get_by_username(
        self, session: AsyncSession, username: str, *, for_update: bool = False
    ) -> User | None:
        query = select(User).where(User.username == normalize_username(username))
        if for_update:
            query = query.with_for_update()
        result = await session.execute(query)
        return result.scalar_one_or_none()

    async def get_by_id(
        self, session: AsyncSession, user_id: uuid.UUID, *, for_update: bool = False
    ) -> User | None:
        return await session.get(User, user_id, with_for_update=for_update)

    async def add(self, session: AsyncSession, user: User) -> User:
        session.add(user)
        await session.flush()
        return user

    async def list_by_status(self, session: AsyncSession, status: UserStatus) -> list[User]:
        result = await session.execute(
            select(User).where(User.status == status.value).order_by(User.created_at.asc())
        )
        return list(result.scalars().all())


class AuthSessionRepository:
    async def get_by_token_hash(self, session: AsyncSession, token_hash: str) -> AuthSession | None:
        result = await session.execute(
            select(AuthSession).where(AuthSession.token_hash == token_hash)
        )
        return result.scalar_one_or_none()

    async def add(self, session: AsyncSession, auth_session: AuthSession) -> AuthSession:
        session.add(auth_session)
        await session.flush()
        return auth_session

    async def revoke_all(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        *,
        keep_auth_session_id: uuid.UUID | None = None,
        now: datetime | None = None,
    ) -> int:
        """撤销某账号全部未注销会话；可保留当前会话（改密场景）。"""
        revoked_at = now or utc_now()
        query = (
            update(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        if keep_auth_session_id is not None:
            query = query.where(AuthSession.auth_session_id != keep_auth_session_id)
        result = await session.execute(query)
        return int(result.rowcount or 0)

    async def count_active(self, session: AsyncSession, user_id: uuid.UUID, now: datetime) -> int:
        """该账号当前有效的会话数（调试与限流诊断用）。"""
        result = await session.execute(
            select(func.count())
            .select_from(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
        return int(result.scalar_one())
