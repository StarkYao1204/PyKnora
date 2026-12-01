"""A 域跨切片权限回归装配：SQLite 内存库 + 端口/服务 + 双租户种子。

覆盖 S-A6 的「跨租户专项回归」：同一用户跨租户角色不同、非成员 403、
库授权矩阵、撤权即时生效、运行/审计的租户与角色隔离。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.platform.adapters.authz import AuthzAdapter
from pyknora.platform.adapters.run import RunAdapter
from pyknora.platform.identity import models as identity_models  # noqa: F401
from pyknora.platform.identity.models import User
from pyknora.platform.model_config import models as model_config_models  # noqa: F401
from pyknora.platform.runtime_control import models as runtime_control_models  # noqa: F401
from pyknora.platform.runtime_control.service import RuntimeControlService
from pyknora.platform.tenancy import models as tenancy_models  # noqa: F401
from pyknora.platform.tenancy.models import Workspace, WorkspaceMember
from pyknora.platform.tenancy.service import TenancyService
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
def authz(session_factory):
    return AuthzAdapter(session_factory)


@pytest.fixture
def run_port(session_factory):
    return RunAdapter(session_factory)


@pytest.fixture
def tenancy(session_factory, authz):
    return TenancyService(session_factory, authz)


@pytest.fixture
def runtime(session_factory):
    return RuntimeControlService(session_factory)


@dataclass
class Seed:
    """双租户种子：admin 在 ws1=ADM、ws2=USE（同人跨租户角色不同）。"""

    ws1: uuid.UUID
    ws2: uuid.UUID
    kb1: uuid.UUID
    admin: uuid.UUID
    contributor: uuid.UUID
    user: uuid.UUID
    outsider: uuid.UUID


@pytest.fixture
def seed(session_factory):
    async def _seed() -> Seed:
        ws1 = uuid.uuid4()
        ws2 = uuid.uuid4()
        kb1 = uuid.uuid4()
        admin = uuid.uuid4()
        contributor = uuid.uuid4()
        user = uuid.uuid4()
        outsider = uuid.uuid4()
        async with session_factory() as session:
            for uid, name in [
                (admin, "admin"),
                (contributor, "contributor"),
                (user, "user"),
                (outsider, "outsider"),
            ]:
                session.add(
                    User(
                        user_id=uid, username=name, display_name=name, password_hash="x"
                    )
                )
            session.add(Workspace(workspace_id=ws1, name="tenant-a"))
            session.add(Workspace(workspace_id=ws2, name="tenant-b"))
            # ws1：admin=ADM、contributor=CON、user=USE
            session.add(
                WorkspaceMember(workspace_id=ws1, user_id=admin, role="WORKSPACE_ADMIN")
            )
            session.add(
                WorkspaceMember(
                    workspace_id=ws1, user_id=contributor, role="CONTRIBUTOR"
                )
            )
            session.add(
                WorkspaceMember(workspace_id=ws1, user_id=user, role="KNOWLEDGE_USER")
            )
            # ws2：admin 仅为 USE（同人跨租户角色不同）
            session.add(
                WorkspaceMember(workspace_id=ws2, user_id=admin, role="KNOWLEDGE_USER")
            )
            await session.commit()
        return Seed(
            ws1=ws1,
            ws2=ws2,
            kb1=kb1,
            admin=admin,
            contributor=contributor,
            user=user,
            outsider=outsider,
        )

    return _seed
