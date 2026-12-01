"""runs / audit_events 读写。

run 查询带 workspace_id 过滤（租户隔离）；audit 分页沿用 keyset（created_at
+ 主键降序），支持按 run_id / action / 时间区间（起始包含、结束不包含）筛选。
时间边界统一转 naive UTC 后与 SQLite 的 created_at 存储表示对齐。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pyknora.platform.runtime_control.models import AuditEvent, Run
from pyknora.shared.web.pagination import decode_cursor, encode_cursor


def encode_keyset(created_at: datetime, key: uuid.UUID) -> str:
    return encode_cursor(f"{created_at.isoformat()}|{key}")


def decode_keyset(cursor: str) -> tuple[datetime, uuid.UUID]:
    raw = decode_cursor(cursor)
    dt_part, _, key_part = raw.partition("|")
    return datetime.fromisoformat(dt_part), uuid.UUID(key_part)


def _naive_utc(value: datetime | None) -> datetime | None:
    """把边界时间统一为 naive UTC，匹配 SQLite 的 created_at 表示。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


class RunRepository:
    async def get(
        self, session: AsyncSession, workspace_id: uuid.UUID, run_id: uuid.UUID
    ) -> Run | None:
        result = await session.execute(
            select(Run).where(Run.workspace_id == workspace_id, Run.run_id == run_id)
        )
        return result.scalar_one_or_none()


class AuditEventRepository:
    async def list_page(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        limit: int,
        cursor: str | None,
        run_id: uuid.UUID | None,
        action: str | None,
        from_at: datetime | None,
        to_at: datetime | None,
    ) -> tuple[list[AuditEvent], str | None]:
        conditions = [AuditEvent.workspace_id == workspace_id]
        if run_id is not None:
            conditions.append(AuditEvent.run_id == run_id)
        if action is not None:
            conditions.append(AuditEvent.action == action)
        if (from_bound := _naive_utc(from_at)) is not None:
            conditions.append(AuditEvent.created_at >= from_bound)
        if (to_bound := _naive_utc(to_at)) is not None:
            conditions.append(AuditEvent.created_at < to_bound)

        q = select(AuditEvent).where(and_(*conditions))
        if cursor:
            c_dt, c_id = decode_keyset(cursor)
            q = q.where(
                or_(
                    AuditEvent.created_at < c_dt,
                    and_(AuditEvent.created_at == c_dt, AuditEvent.audit_id < c_id),
                )
            )
        q = q.order_by(AuditEvent.created_at.desc(), AuditEvent.audit_id.desc()).limit(
            limit + 1
        )
        rows = list((await session.execute(q)).scalars())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_keyset(last.created_at, last.audit_id)
        return rows, next_cursor
