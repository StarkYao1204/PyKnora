"""runtime 端口实现测试装配：SQLite 内存库 + 建表 + RunPort 实例。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# 导入模型，把 runtime 的表注册进 Base.metadata（供 create_all）。
from pyknora.modules.runtime import models as runtime_models  # noqa: F401
from pyknora.modules.runtime.adapters.run import RunAdapter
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
def run_port(session_factory):
    return RunAdapter(session_factory)
