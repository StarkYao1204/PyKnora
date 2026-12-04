"""identity 切片夹具：SQLite 内存库、IdentityService 与手动装配的测试 app。"""

from __future__ import annotations

import types
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from pyknora.app.error_handlers import register_error_handlers
from pyknora.app.routers import api_router
from pyknora.modules.identity.accounts import models as identity_models  # noqa: F401
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.registration import RegistrationService
from pyknora.modules.identity.accounts.repository import normalize_username
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.modules.identity.adapters.authz import AuthzAdapter
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.service import TenancyService
from pyknora.settings import Settings
from pyknora.shared.db.base import Base
from pyknora.shared.security.passwords import hash_password
from pyknora.shared.web.request_context import REQUEST_ID_HEADER, resolve_request_id

ADMIN_CODE = "test-admin-code"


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
def identity(session_factory):
    return IdentityService(session_factory, session_ttl_seconds=3600)


@pytest.fixture
def create_user(session_factory):
    async def _create(
        username: str = "alice",
        password: str = "secret",
        display_name: str = "Alice",
        *,
        with_membership: bool = True,
    ):
        user_id = uuid.uuid4()
        workspace_id = uuid.uuid4()
        async with session_factory() as session:
            session.add(
                User(
                    user_id=user_id,
                    username=normalize_username(username),
                    display_name=display_name,
                    password_hash=hash_password(password),
                )
            )
            if with_membership:
                # 登录要求账号是某个工作区里启用的成员。
                session.add(Workspace(workspace_id=workspace_id, name=f"{username} 的工作区"))
                session.add(
                    WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role="USER")
                )
            await session.commit()
        return user_id

    return _create


@pytest.fixture
def app(session_factory):
    settings = Settings(
        _env_file=None,
        app_env="test",
        session_cookie_secure=False,
        admin_register_code=ADMIN_CODE,
    )
    authz = AuthzAdapter(session_factory)
    identity = IdentityService(session_factory, settings.session_ttl_seconds)
    application = FastAPI()
    application.state.settings = settings
    application.state.session_factory = session_factory
    application.state.container = types.SimpleNamespace(
        session_factory=session_factory,
        identity=identity,
        authz=authz,
        tenancy=TenancyService(session_factory),
        registration=RegistrationService(
            session_factory,
            identity,
            rate_limiter=LoginRateLimiter(
                max_failures=settings.register_rate_limit_max,
                window_seconds=settings.register_rate_limit_window_seconds,
                cooldown_seconds=settings.register_rate_limit_cooldown_seconds,
            ),
        ),
    )
    register_error_handlers(application)
    application.include_router(api_router)

    @application.middleware("http")
    async def request_id_middleware(request, call_next):
        rid = resolve_request_id(request)
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = str(rid)
        return response

    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


@pytest.fixture
def login_as():
    async def _login(client, username: str, password: str, *, expected_status: int = 200):
        csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
        response = await client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == expected_status
        if expected_status == 200:
            return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}
        return {}

    return _login
