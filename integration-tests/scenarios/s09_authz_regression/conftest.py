"""越权回归专项（AUTH-01~12）装配。

提供两套夹具：
- 真实 identity 栈（内存 SQLite + AuthzAdapter + TenancyService + RunAdapter）：授权判定层；
- devtools Fake 栈（FakeAuthzPort / ContentReader / RetrievalPort / IndexWrite / ModelConfig）：
  检索与引用层，验证范围过滤与二次鉴权。

HTTP API 层（真实 FastAPI 应用、Cookie 会话、CSRF）见 test_authz_http.py。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.contracts.enums import ModelConfigStatus, ModelType, Role
from pyknora.contracts.models import ModelRuntime
from pyknora.devtools.fakes import (
    FakeAuthzPort,
    FakeContentReader,
    FakeIndexWritePort,
    FakeModelConfigPort,
    FakeRetrievalPort,
    InMemoryIndexStore,
)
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

# ── 真实 identity 栈 ──────────────────────────────────────────────────────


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
        kb_a, kb_b = uuid.uuid4(), uuid.uuid4()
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
                KnowledgeBase(kb_id=kb_a, workspace_id=ws_a, owner_user_id=bob, name="A 库")
            )
            session.add(
                KnowledgeBase(kb_id=kb_b, workspace_id=ws_b, owner_user_id=user_b, name="B 库")
            )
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
            admin_a=admin_a,
            admin_b=admin_b,
            alice=alice,
            bob=bob,
            user_b=user_b,
            outsider=outsider,
        )

    return _seed


# ── devtools Fake 栈（检索 / 引用层）────────────────────────────────────


@dataclass
class FakeEnv:
    """两工作区的确定性 Fake 环境：alice 是 A 的管理员，bob 是 A 的用户，eve 是 B 的管理员。"""

    ws_a: UUID
    ws_b: UUID
    kb_a: UUID
    kb_b: UUID
    alice: UUID
    bob: UUID
    eve: UUID
    cfg_a: UUID
    authz: FakeAuthzPort
    store: InMemoryIndexStore
    reader: FakeContentReader
    retrieval: FakeRetrievalPort
    index_write: FakeIndexWritePort
    model_config: FakeModelConfigPort


@pytest.fixture
def fake_env() -> FakeEnv:
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    kb_a, kb_b = uuid.uuid4(), uuid.uuid4()
    alice, bob, eve = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cfg_a = UUID("10000000-0000-4000-8000-000000000a01")

    authz = FakeAuthzPort()
    authz.register_kb(ws_a, kb_a)
    authz.register_kb(ws_b, kb_b)
    authz.set_member(ws_a, alice, Role.WORKSPACE_ADMIN)
    authz.set_member(ws_a, bob, Role.USER)
    authz.set_member(ws_b, eve, Role.WORKSPACE_ADMIN)

    store = InMemoryIndexStore()
    model_config = FakeModelConfigPort()
    model_config.register_config(
        ModelRuntime(
            workspace_id=ws_a,
            model_config_id=cfg_a,
            model_type=ModelType.EMBEDDING,
            config_version=1,
            provider="mock",
            endpoint="https://mock-embeddings/v1/embeddings",
            model_name="mock-embed-8",
            api_key=SecretStr("sk-test-a"),
            timeout_ms=5000,
            embedding_dimension=8,
        ),
        status=ModelConfigStatus.ACTIVE,
    )

    reader = FakeContentReader(authz=authz, store=store)
    retrieval = FakeRetrievalPort(store=store, model_config=model_config)
    index_write = FakeIndexWritePort(store=store)
    return FakeEnv(
        ws_a=ws_a,
        ws_b=ws_b,
        kb_a=kb_a,
        kb_b=kb_b,
        alice=alice,
        bob=bob,
        eve=eve,
        cfg_a=cfg_a,
        authz=authz,
        store=store,
        reader=reader,
        retrieval=retrieval,
        index_write=index_write,
        model_config=model_config,
    )
