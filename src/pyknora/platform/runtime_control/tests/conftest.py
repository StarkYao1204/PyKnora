"""runtime_control 切片夹具：SQLite 内存库 + RuntimeControlService 与运行/审计种子。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.platform.identity import models as identity_models  # noqa: F401
from pyknora.platform.identity.models import User
from pyknora.platform.model_config import models as model_config_models  # noqa: F401
from pyknora.platform.runtime_control import models as runtime_control_models  # noqa: F401
from pyknora.platform.runtime_control.models import AuditEvent, Run
from pyknora.platform.runtime_control.service import RuntimeControlService
from pyknora.platform.tenancy import models as tenancy_models  # noqa: F401
from pyknora.platform.tenancy.models import Workspace, WorkspaceMember
from pyknora.shared.db.base import Base


@pytest.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def service(session_factory):
    return RuntimeControlService(session_factory)


@pytest.fixture
def seed(session_factory):
    """建 ADM + CON 两成员工作区，落一条 CON 发起的 run 与两条审计，返回相关 ID。"""

    async def _seed() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
        ws_id = uuid.uuid4()
        adm = uuid.uuid4()
        con = uuid.uuid4()
        run_id = uuid.uuid4()
        now = datetime.now(UTC)
        async with session_factory() as session:
            session.add(
                User(user_id=adm, username="adm", display_name="adm", password_hash="x")
            )
            session.add(
                User(user_id=con, username="con", display_name="con", password_hash="x")
            )
            session.add(Workspace(workspace_id=ws_id, name="ws"))
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=adm, role="WORKSPACE_ADMIN")
            )
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=con, role="CONTRIBUTOR")
            )
            session.add(
                Run(
                    run_id=run_id,
                    request_id=uuid.uuid4(),
                    workspace_id=ws_id,
                    kind="INGEST",
                    status="COMPLETED",
                    actor_id=con,
                    actor_type="USER",
                    started_at=now,
                    finished_at=now,
                )
            )
            session.add(
                AuditEvent(
                    audit_id=uuid.uuid4(),
                    workspace_id=ws_id,
                    actor_id=con,
                    request_id=uuid.uuid4(),
                    action="INGEST_STARTED",
                    outcome="SUCCESS",
                    target_type="DOCUMENT",
                    run_id=run_id,
                )
            )
            session.add(
                AuditEvent(
                    audit_id=uuid.uuid4(),
                    workspace_id=ws_id,
                    actor_id=adm,
                    request_id=uuid.uuid4(),
                    action="MEMBER_ADDED",
                    outcome="SUCCESS",
                    target_type="MEMBER",
                    run_id=None,
                )
            )
            await session.commit()
        return adm, con, ws_id, run_id

    return _seed
