"""knowledge 切片夹具：SQLite 内存库、AuthzAdapter、KnowledgeService。

沿用 identity/tenancy/tests 的夹具模式：SQLite 内存库 + StaticPool，经
``import_module_tables()`` 注册全量 ORM 表后 ``create_all`` 建表，不跑 Alembic
迁移（迁移链由单独的迁移测试负责，单元切片只看业务行为）。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.knowledge.service import KnowledgeService
from pyknora.shared.db.metadata import import_module_tables


@pytest.fixture
async def session_factory():
    """SQLite 内存库 + 全量表，供 service 与 authz 共用同一连接池。"""
    # 先导入全部模块的表定义，确保 KnowledgeBase/KbAccess 等已注册进 Base.metadata
    import_module_tables()
    from pyknora.shared.db.base import Base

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
def authz(session_factory) -> AuthzAdapter:
    """真实 AuthzAdapter：grant_creator 写入 KbAccess 授权走真实实现。"""
    return AuthzAdapter(session_factory)


@pytest.fixture
def service(session_factory, authz) -> KnowledgeService:
    return KnowledgeService(session_factory, authz)


def make_ctx(
    *,
    actor_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    role: Role = Role.WORKSPACE_ADMIN,
) -> AuthContext:
    """构造最小可用的 AuthContext（不经过 resolve，直接由测试指定角色）。"""
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=actor_id or uuid.uuid4(),
        workspace_id=workspace_id or uuid.uuid4(),
        role=role,
        auth_session_id=None,
    )
