"""tenancy 切片夹具：SQLite 内存库、AuthzAdapter、TenancyService 与双租户种子。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.platform.adapters.authz import AuthzAdapter
from pyknora.platform.identity import models as identity_models  # noqa: F401
from pyknora.platform.identity.models import User
from pyknora.platform.identity.repository import normalize_username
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
def tenancy(session_factory, authz):
    return TenancyService(session_factory, authz)


@pytest.fixture
def seed(session_factory):
    """建单租户三角色（ADM/CON/USE），返回 (adm, con, use, ws_id, kb_id)。"""

    async def _seed() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
        ws_id = uuid.uuid4()
        kb_id = uuid.uuid4()
        adm = uuid.uuid4()
        con = uuid.uuid4()
        use = uuid.uuid4()
        async with session_factory() as session:
            for uid, name in [(adm, "adm"), (con, "con"), (use, "use")]:
                session.add(
                    User(
                        user_id=uid, username=name, display_name=name, password_hash="x"
                    )
                )
            session.add(Workspace(workspace_id=ws_id, name="ws"))
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=adm, role="WORKSPACE_ADMIN")
            )
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=con, role="CONTRIBUTOR")
            )
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=use, role="KNOWLEDGE_USER")
            )
            await session.commit()
        return adm, con, use, ws_id, kb_id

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
