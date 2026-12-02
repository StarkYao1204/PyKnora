"""越权回归专项（AUTH-01~12）装配。

提供两套夹具：
- 真实 identity 栈（内存 SQLite + AuthzAdapter + TenancyService + RunAdapter）：授权判定层；
- devtools Fake 栈（FakeAuthzPort / ContentReader / RetrievalPort / IndexWrite / ModelConfig）：
  检索与引用层，在 B/C 真实现到位前先行验证范围过滤与二次鉴权。

HTTP API 层的端到端拦截（伪造 body role、真实知识库/上传/检索路由）在 M2 联调补。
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

from pyknora.contracts.enums import GrantLevel, ModelConfigStatus, ModelType, Role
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
from pyknora.modules.models.config import models as model_config_models  # noqa: F401
from pyknora.modules.runtime import models as runtime_control_models  # noqa: F401
from pyknora.modules.runtime.adapters.run import RunAdapter
from pyknora.modules.runtime.service import RuntimeControlService
from pyknora.shared.db.base import Base

# ── 真实 identity 栈（与 s01 同构）──────────────────────────────────────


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
def run_port(session_factory):
    return RunAdapter(session_factory)


@pytest.fixture
def tenancy(session_factory, authz):
    return TenancyService(session_factory, authz)


@pytest.fixture
def runtime(session_factory):
    return RuntimeControlService(session_factory)


@dataclass
class Seed:
    """双租户种子：admin 在 ws1=ADM、ws2=USE（同人跨租户角色不同）。"""

    ws1: uuid.UUID
    ws2: uuid.UUID
    kb1: uuid.UUID
    admin: uuid.UUID
    contributor: uuid.UUID
    user: uuid.UUID
    outsider: uuid.UUID


@pytest.fixture
def seed(session_factory):
    async def _seed() -> Seed:
        ws1 = uuid.uuid4()
        ws2 = uuid.uuid4()
        kb1 = uuid.uuid4()
        admin = uuid.uuid4()
        contributor = uuid.uuid4()
        user = uuid.uuid4()
        outsider = uuid.uuid4()
        async with session_factory() as session:
            for uid, name in [
                (admin, "admin"),
                (contributor, "contributor"),
                (user, "user"),
                (outsider, "outsider"),
            ]:
                session.add(User(user_id=uid, username=name, display_name=name, password_hash="x"))
            session.add(Workspace(workspace_id=ws1, name="tenant-a"))
            session.add(Workspace(workspace_id=ws2, name="tenant-b"))
            session.add(WorkspaceMember(workspace_id=ws1, user_id=admin, role="WORKSPACE_ADMIN"))
            session.add(WorkspaceMember(workspace_id=ws1, user_id=contributor, role="CONTRIBUTOR"))
            session.add(WorkspaceMember(workspace_id=ws1, user_id=user, role="KNOWLEDGE_USER"))
            session.add(WorkspaceMember(workspace_id=ws2, user_id=admin, role="KNOWLEDGE_USER"))
            await session.commit()
        return Seed(
            ws1=ws1,
            ws2=ws2,
            kb1=kb1,
            admin=admin,
            contributor=contributor,
            user=user,
            outsider=outsider,
        )

    return _seed


# ── devtools Fake 栈（检索 / 引用层）────────────────────────────────────


@dataclass
class FakeEnv:
    """两租户双库的确定性 Fake 环境：alice 在 ws_a=ADM、ws_b=USE；bob 在 ws_a=CON。"""

    ws_a: UUID
    ws_b: UUID
    kb_a: UUID
    kb_b: UUID
    alice: UUID
    bob: UUID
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
    alice, bob = uuid.uuid4(), uuid.uuid4()
    cfg_a = UUID("10000000-0000-4000-8000-000000000a01")

    authz = FakeAuthzPort()
    authz.register_kb(ws_a, kb_a)
    authz.register_kb(ws_b, kb_b)
    authz.set_member(ws_a, alice, Role.WORKSPACE_ADMIN)
    authz.set_member(ws_a, bob, Role.CONTRIBUTOR)
    authz.set_member(ws_b, alice, Role.KNOWLEDGE_USER)
    authz.set_grant(ws_a, kb_a, bob, GrantLevel.WRITE)
    authz.set_grant(ws_b, kb_b, alice, GrantLevel.READ)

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
        cfg_a=cfg_a,
        authz=authz,
        store=store,
        reader=reader,
        retrieval=retrieval,
        index_write=index_write,
        model_config=model_config,
    )
