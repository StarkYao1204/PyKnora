"""knowledge 切片夹具：SQLite 内存库 + FakeAuthzPort + KnowledgeService。

跨模块协作只经 contracts/ 的端口与类型；授权依赖用 devtools 的 FakeAuthzPort
（内存实现，符合 AuthzPort 契约），不 import identity 模块的实现，避免违反
import-linter 的「模块互不导入」护栏。数据库只建 knowledge 域的表。

权限模型是「管理员 / 用户」两角色 + 文档归属：库级授权不存在了；FakeAuthzPort
要求库必须先登记（``register_kb``），真实装配里这一步由数据库里的库记录承担。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.knowledge import KbView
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
    """内存 FakeAuthzPort：管理员 MANAGE，用户 READ / WRITE；库须先 register_kb。"""
    return FakeAuthzPort()


@pytest.fixture
def service(session_factory, authz) -> KnowledgeService:
    return KnowledgeService(session_factory, authz)


@pytest.fixture
def doc_service(session_factory) -> DocumentService:
    """不带鉴权的 DocumentService：只验证数据层行为。"""
    return DocumentService(session_factory)


@pytest.fixture
def guarded_documents(session_factory, authz) -> DocumentService:
    """带鉴权的 DocumentService：库级权限与归属过滤都生效（与真实装配一致）。"""
    return DocumentService(session_factory, authz)


@pytest.fixture
def make_kb(service, authz) -> Callable[..., Awaitable[KbView]]:
    """建一个知识库并登记到 FakeAuthzPort（真实装配里由数据库承担登记这一步）。"""

    async def _make(
        ctx: AuthContext, *, name: str = "测试库", owner_user_id: uuid.UUID | None = None
    ) -> KbView:
        view = await service.create_knowledge_base(ctx, name=name, owner_user_id=owner_user_id)
        authz.register_kb(ctx.workspace_id, view.kb_id)
        return view

    return _make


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
