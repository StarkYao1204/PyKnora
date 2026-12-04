"""身份域存储模型：账号与服务端会话。

- ``User``：内置账号。自助注册的账号先处于 PENDING，管理员审核通过后才能登录。
- ``AuthSession``：服务端会话，只存令牌的 SHA-256 摘要；角色随请求重查，不落在会话行里。
- ``LoginRateBucket``：登录 / 注册限流的失败窗口与冷却，跨进程共享。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.shared.db.base import Base


class User(Base):
    """账号；username 规范化后唯一，密码以加盐哈希保存。"""

    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    username: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # PENDING / ACTIVE / REJECTED（契约枚举 UserStatus 的值）。
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="ACTIVE")
    # 审核人、审核时间；被拒绝时附原因。重新提交注册会清空这三项。
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuthSession(Base):
    """服务端会话；token_hash 存会话令牌摘要，角色随请求重查。"""

    __tablename__ = "auth_sessions"
    __table_args__ = (Index("uq_auth_sessions_token_hash", "token_hash", unique=True),)

    auth_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.user_id"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LoginRateBucket(Base):
    """Per-client failures and cooldown, using Unix timestamps across workers."""

    __tablename__ = "login_rate_buckets"

    client_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    locked_until: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
