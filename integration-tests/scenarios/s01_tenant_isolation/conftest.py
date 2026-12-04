"""工作区隔离场景装配：SQLite 内存库 + 真实端口/服务 + 双工作区两角色种子。

覆盖「跨工作区专项回归」：一个账号只属一个工作区、非成员 403、两角色的库级权限、
停用即时生效、运行/审计的工作区与角色隔离。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.modules.identity.accounts import models as identity_models  # noqa: F401
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy import models as tenancy_models  # noqa: F401
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.modules.knowledge import models as knowledge_models  # noqa: F401
from pyknora.modules.knowledge.models import KnowledgeBase
from pyknora.modules.knowledge.scope import KnowledgeScopeAdapter
from pyknora.modules.models.config import models as model_config_models  # noqa: F401
from pyknora.modules.runtime import models as runtime_control_models  # noqa: F401
from pyknora.modules.runtime.adapters.run import RunAdapter
from pyknora.modules.runtime.service import RuntimeControlService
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
    """与真实装配一致：鉴权适配器接上知识库存在性校验端口。"""
    return AuthzAdapter(session_factory, kb_scope=KnowledgeScopeAdapter(session_factory))


@pytest.fixture
def run_port(session_factory):
    return RunAdapter(session_factory)


@pytest.fixture
def tenancy(session_factory):
    return TenancyService(session_factory)


@pytest.fixture
def runtime(session_factory):
    return RuntimeControlService(session_factory)


@dataclass
class Seed:
    """双工作区两角色种子：一个账号只属一个工作区，每个工作区恰有一位管理员。"""

    ws_a: uuid.UUID
    ws_b: uuid.UUID
    kb_a: uuid.UUID
    kb_b: uuid.UUID
    deleted_kb: uuid.UUID
    admin_a: uuid.UUID
    admin_b: uuid.UUID
    alice: uuid.UUID
    bob: uuid.UUID
    user_b: uuid.UUID
    outsider: uuid.UUID


@pytest.fixture
def seed(session_factory):
    async def _seed() -> Seed:
        ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
        kb_a, kb_b, deleted_kb = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        admin_a, admin_b = uuid.uuid4(), uuid.uuid4()
        alice, bob, user_b, outsider = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        async with session_factory() as session:
            for uid, name in (
                (admin_a, "admin-a"),
                (alice, "alice"),
                (bob, "bob"),
                (admin_b, "admin-b"),
                (user_b, "user-b"),
                (outsider, "outsider"),
            ):
                session.add(User(user_id=uid, username=name, display_name=name, password_hash="x"))
            session.add(Workspace(workspace_id=ws_a, name="workspace-a"))
            session.add(Workspace(workspace_id=ws_b, name="workspace-b"))
            session.add(
                KnowledgeBase(kb_id=kb_a, workspace_id=ws_a, owner_user_id=alice, name="A 库")
            )
            session.add(
                KnowledgeBase(kb_id=kb_b, workspace_id=ws_b, owner_user_id=user_b, name="B 库")
            )
            session.add(
                KnowledgeBase(
                    kb_id=deleted_kb,
                    workspace_id=ws_a,
                    owner_user_id=alice,
                    name="已删库",
                    deleted_at=datetime.now(UTC),
                )
            )
            # A：一位管理员 + 两位用户；B：另一位管理员 + 一位用户。没有任何账号同时属于两个工作区。
            for ws, uid, role in (
                (ws_a, admin_a, "WORKSPACE_ADMIN"),
                (ws_a, alice, "USER"),
                (ws_a, bob, "USER"),
                (ws_b, admin_b, "WORKSPACE_ADMIN"),
                (ws_b, user_b, "USER"),
            ):
                session.add(WorkspaceMember(workspace_id=ws, user_id=uid, role=role))
            await session.commit()
        return Seed(
            ws_a=ws_a,
            ws_b=ws_b,
            kb_a=kb_a,
            kb_b=kb_b,
            deleted_kb=deleted_kb,
            admin_a=admin_a,
            admin_b=admin_b,
            alice=alice,
            bob=bob,
            user_b=user_b,
            outsider=outsider,
        )

    return _seed
