"""workspace / members / kb_access 读写。

kb_id 跨域只存 ID 不建外键（见 models.KbAccess）；库归属校验由调用方经
KnowledgeScopePort 完成，仓库层不做。分页统一 keyset（created_at + 主键键
降序），cursor 用不透明 base64url 编码。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.contracts.enums import Role
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import KbAccess, Workspace, WorkspaceMember
from pyknora.shared.web.pagination import decode_cursor, encode_cursor


def encode_keyset(created_at: datetime, key: uuid.UUID) -> str:
    return encode_cursor(f"{created_at.isoformat()}|{key}")


def decode_keyset(cursor: str) -> tuple[datetime, uuid.UUID]:
    raw = decode_cursor(cursor)
    dt_part, _, key_part = raw.partition("|")
    return datetime.fromisoformat(dt_part), uuid.UUID(key_part)


class WorkspaceRepository:
    async def get(self, session: AsyncSession, workspace_id: uuid.UUID) -> Workspace | None:
        return await session.get(Workspace, workspace_id)

    async def lock_active(self, session: AsyncSession, workspace_id: uuid.UUID) -> bool:
        result = await session.execute(
            select(Workspace.workspace_id)
            .where(Workspace.workspace_id == workspace_id, Workspace.deleted_at.is_(None))
            .with_for_update()
        )
        return result.scalar_one_or_none() is not None

    async def add(self, session: AsyncSession, workspace: Workspace) -> Workspace:
        session.add(workspace)
        await session.flush()
        return workspace

    async def list_by_member_page(
        self, session: AsyncSession, user_id: uuid.UUID, limit: int, cursor: str | None
    ) -> tuple[list[tuple[WorkspaceMember, Workspace]], str | None]:
        q = (
            select(WorkspaceMember, Workspace)
            .join(Workspace, WorkspaceMember.workspace_id == Workspace.workspace_id)
            .where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.enabled.is_(True),
                Workspace.deleted_at.is_(None),
            )
        )
        if cursor:
            c_dt, c_ws = decode_keyset(cursor)
            q = q.where(
                or_(
                    WorkspaceMember.created_at < c_dt,
                    and_(
                        WorkspaceMember.created_at == c_dt,
                        WorkspaceMember.workspace_id < c_ws,
                    ),
                )
            )
        q = q.order_by(
            WorkspaceMember.created_at.desc(), WorkspaceMember.workspace_id.desc()
        ).limit(limit + 1)
        rows = list((await session.execute(q)).all())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last_member, _ = rows[-1]
            next_cursor = encode_keyset(last_member.created_at, last_member.workspace_id)
        return rows, next_cursor


class MemberRepository:
    async def get(
        self, session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> WorkspaceMember | None:
        return await session.get(WorkspaceMember, (workspace_id, user_id))

    async def add(self, session: AsyncSession, member: WorkspaceMember) -> WorkspaceMember:
        session.add(member)
        await session.flush()
        return member

    async def delete(self, session: AsyncSession, member: WorkspaceMember) -> None:
        await session.delete(member)
        await session.flush()

    async def count_admins(self, session: AsyncSession, workspace_id: uuid.UUID) -> int:
        result = await session.execute(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role == Role.WORKSPACE_ADMIN.value,
                WorkspaceMember.enabled.is_(True),
            )
        )
        return result.scalar_one()

    async def has_other_workspace(
        self, session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        membership = select(WorkspaceMember.user_id).where(
            WorkspaceMember.user_id == user_id, WorkspaceMember.workspace_id != workspace_id
        )
        return bool(await session.scalar(select(membership.exists())))

    async def list_page(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        limit: int,
        cursor: str | None,
    ) -> tuple[list[tuple[WorkspaceMember, User]], str | None]:
        q = (
            select(WorkspaceMember, User)
            .join(User, WorkspaceMember.user_id == User.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
        )
        if cursor:
            c_dt, c_uid = decode_keyset(cursor)
            q = q.where(
                or_(
                    WorkspaceMember.created_at < c_dt,
                    and_(
                        WorkspaceMember.created_at == c_dt,
                        WorkspaceMember.user_id < c_uid,
                    ),
                )
            )
        q = q.order_by(WorkspaceMember.created_at.desc(), WorkspaceMember.user_id.desc()).limit(
            limit + 1
        )
        rows = list((await session.execute(q)).all())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last_member, _ = rows[-1]
            next_cursor = encode_keyset(last_member.created_at, last_member.user_id)
        return rows, next_cursor


class KbAccessRepository:
    async def get(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        kb_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> KbAccess | None:
        return await session.get(KbAccess, (workspace_id, kb_id, user_id))

    async def add(self, session: AsyncSession, grant: KbAccess) -> KbAccess:
        session.add(grant)
        await session.flush()
        return grant

    async def delete(self, session: AsyncSession, grant: KbAccess) -> None:
        await session.delete(grant)
        await session.flush()

    async def delete_for_user(
        self, session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> None:
        await session.execute(
            delete(KbAccess).where(
                KbAccess.workspace_id == workspace_id,
                KbAccess.user_id == user_id,
            )
        )

    async def list_page(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        kb_id: uuid.UUID,
        limit: int,
        cursor: str | None,
    ) -> tuple[list[KbAccess], str | None]:
        q = select(KbAccess).where(KbAccess.workspace_id == workspace_id, KbAccess.kb_id == kb_id)
        if cursor:
            c_dt, c_uid = decode_keyset(cursor)
            q = q.where(
                or_(
                    KbAccess.created_at < c_dt,
                    and_(KbAccess.created_at == c_dt, KbAccess.user_id < c_uid),
                )
            )
        q = q.order_by(KbAccess.created_at.desc(), KbAccess.user_id.desc()).limit(limit + 1)
        rows = list((await session.execute(q)).scalars())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_keyset(last.created_at, last.user_id)
        return rows, next_cursor
