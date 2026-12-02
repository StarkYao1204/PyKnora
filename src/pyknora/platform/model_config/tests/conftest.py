"""model_config 切片夹具：SQLite 内存库 + ModelConfigService（默认 Mock 探测）。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.platform.identity import models as identity_models  # noqa: F401
from pyknora.platform.identity.models import User
from pyknora.platform.model_config import models as model_config_models  # noqa: F401
from pyknora.platform.model_config.service import ModelConfigService
from pyknora.platform.runtime_control import models as runtime_control_models  # noqa: F401
from pyknora.platform.tenancy import models as tenancy_models  # noqa: F401
from pyknora.platform.tenancy.models import Workspace, WorkspaceMember
from pyknora.shared.db.base import Base
from pyknora.shared.security.envelope import derive_master_key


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
    return ModelConfigService(
        session_factory, derive_master_key("test-master-key"), key_version=1
    )


@pytest.fixture
def workspace(session_factory):
    """建单管理员工作区，返回 (adm_id, ws_id)。"""

    async def _make() -> tuple[uuid.UUID, uuid.UUID]:
        ws_id = uuid.uuid4()
        adm = uuid.uuid4()
        async with session_factory() as session:
            session.add(
                User(user_id=adm, username="adm", display_name="adm", password_hash="x")
            )
            session.add(Workspace(workspace_id=ws_id, name="ws"))
            session.add(
                WorkspaceMember(workspace_id=ws_id, user_id=adm, role="WORKSPACE_ADMIN")
            )
            await session.commit()
        return adm, ws_id

    return _make
