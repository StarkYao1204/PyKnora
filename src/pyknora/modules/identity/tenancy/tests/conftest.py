"""tenancy 切片夹具：SQLite 内存库、AuthzAdapter、TenancyService 与两角色种子。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.modules.identity.accounts import models as identity_models  # noqa: F401
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.repository import normalize_username
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy import models as tenancy_models  # noqa: F401
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.service import TenancyService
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
def tenancy(session_factory):
    return TenancyService(session_factory)


@pytest.fixture
def seed(session_factory):
    """建一个工作区（一位管理员 + 一位普通用户），返回 (adm, usr, ws_id)。"""

    async def _seed() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        ws_id = uuid.uuid4()
        adm = uuid.uuid4()
        usr = uuid.uuid4()
        async with session_factory() as session:
            for uid, name in [(adm, "adm"), (usr, "usr")]:
                session.add(User(user_id=uid, username=name, display_name=name, password_hash="x"))
            session.add(Workspace(workspace_id=ws_id, name="ws"))
            session.add(WorkspaceMember(workspace_id=ws_id, user_id=adm, role="WORKSPACE_ADMIN"))
            session.add(WorkspaceMember(workspace_id=ws_id, user_id=usr, role="USER"))
            await session.commit()
        return adm, usr, ws_id

    return _seed


@pytest.fixture
def create_user(session_factory):
    async def _create(username: str) -> uuid.UUID:
        user_id = uuid.uuid4()
        async with session_factory() as session:
            session.add(
                User(
                    user_id=user_id,
                    username=normalize_username(username),
                    display_name=username,
                    password_hash="x",
                )
            )
            await session.commit()
        return user_id

    return _create
