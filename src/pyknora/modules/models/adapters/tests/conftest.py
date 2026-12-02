"""models 端口实现测试装配：SQLite 内存库 + 建表 + ModelConfigPort 实例。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# 导入模型，把表注册进 Base.metadata（供 create_all）。授权判断依赖 identity 的工作区与成员表。
from pyknora.modules.identity.tenancy import models as tenancy_models  # noqa: F401
from pyknora.modules.models.adapters.model_config import ModelConfigAdapter
from pyknora.modules.models.config import models as model_config_models  # noqa: F401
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
def model_config(session_factory):
    return ModelConfigAdapter(session_factory, derive_master_key("test-master-key"))
