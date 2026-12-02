"""knowledge 切片夹具：SQLite 内存库 + FakeAuthzPort + KnowledgeService。

跨模块协作只经 contracts/ 的端口与类型；授权依赖用 devtools 的 FakeAuthzPort
（内存实现，符合 AuthzPort 契约），不 import identity 模块的实现，避免违反
import-linter 的「模块互不导入」护栏。数据库只建 knowledge 域的表。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.modules.knowledge import models as knowledge_models  # noqa: F401
from pyknora.modules.knowledge.service import DocumentService, KnowledgeService
from pyknora.shared.db.base import Base


@pytest.fixture
async def session_factory():
    """SQLite 内存库，仅建 knowledge 域的表（授权走内存 Fake，不落库）。"""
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
def authz() -> FakeAuthzPort:
    """内存 FakeAuthzPort：grant_creator 校验成员 can_create_kb 并登记 MANAGE 授权。"""
    return FakeAuthzPort()


@pytest.fixture
def service(session_factory, authz) -> KnowledgeService:
    return KnowledgeService(session_factory, authz)


@pytest.fixture
def doc_service(session_factory) -> DocumentService:
    """DocumentService（文档/版本登记），不依赖 authz。"""
    return DocumentService(session_factory)


def make_ctx(
    *,
    actor_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    role: Role = Role.WORKSPACE_ADMIN,
) -> AuthContext:
    """构造最小可用的 AuthContext（不经 resolve，直接由测试指定角色）。"""
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=actor_id or uuid.uuid4(),
        workspace_id=workspace_id or uuid.uuid4(),
        role=role,
        auth_session_id=None,
    )
