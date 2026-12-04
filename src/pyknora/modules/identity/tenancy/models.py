"""租户域存储模型：工作区与成员。

权限模型是「管理员 / 用户」两角色 + 文档归属：库级授权表（kb_access）已下线。
一个账号只属于一个工作区（成员表的 user_id 唯一）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from pyknora.shared.db.base import Base


class Workspace(Base):
    """工作区即租户隔离边界；删除态立即阻断普通访问。"""

    __tablename__ = "workspaces"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.workspace_id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkspaceMember(Base):
    """成员：一个账号最多一行（user_id 唯一），角色只有 WORKSPACE_ADMIN / USER。

    ``enabled`` 为假表示被停用：立刻失去访问权，可随时恢复。
    """

    __tablename__ = "workspace_members"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.workspace_id"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.user_id"), primary_key=True, unique=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
