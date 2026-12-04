"""自助注册、管理员审核与验证码建管理员：服务层。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from pyknora.contracts.enums import ActorType, Role, UserStatus
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.accounts.rate_limit import LoginRateLimiter
from pyknora.modules.identity.accounts.registration import RegistrationService
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.identity.tenancy.service import TenancyService

PASSWORD = "a long enough password"
NEW_PASSWORD = "another long password"


def _admin_ctx(workspace_id: uuid.UUID, *, admin_id: uuid.UUID) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=admin_id,
        workspace_id=workspace_id,
        role=Role.WORKSPACE_ADMIN,
        auth_session_id=None,
    )


def _user_ctx(workspace_id: uuid.UUID) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=workspace_id,
        role=Role.USER,
        auth_session_id=None,
    )


async def _admin_workspace(session_factory) -> tuple[uuid.UUID, uuid.UUID]:
    """建一个带管理员的工作区，返回 (admin_id, workspace_id)。"""
    admin_id, workspace_id = uuid.uuid4(), uuid.uuid4()
    async with session_factory() as session:
        session.add(
            User(
                user_id=admin_id,
                username=f"admin-{admin_id.hex[:8]}",
                display_name="Admin",
                password_hash="x",
            )
        )
        session.add(Workspace(workspace_id=workspace_id, name="ws"))
        session.add(
            WorkspaceMember(
                workspace_id=workspace_id, user_id=admin_id, role=Role.WORKSPACE_ADMIN.value
            )
        )
        await session.commit()
    return admin_id, workspace_id


async def _user_named(session_factory, username: str) -> User | None:
    async with session_factory() as session:
        return (await session.scalars(select(User).where(User.username == username))).first()


@pytest.fixture
def registration(app):
    return app.state.container.registration


@pytest.fixture
def identity(app):
    return app.state.container.identity


# ── 自助注册 ──────────────────────────────────────────────────────────────


async def test_register_creates_a_pending_account(registration, session_factory) -> None:
    view = await registration.register(
        username=" New.User ", password=PASSWORD, display_name="New", client_ip="ip"
    )
    assert view.username == "new.user"
    assert view.status is UserStatus.PENDING
    user = await _user_named(session_factory, "new.user")
    assert user.status == UserStatus.PENDING.value
    assert user.reviewed_by is None
    # 待审核的账号没有加入任何工作区。
    async with session_factory() as session:
        assert (
            await session.scalars(
                select(WorkspaceMember).where(WorkspaceMember.user_id == view.user_id)
            )
        ).first() is None


async def test_register_rejects_usernames_already_in_use(registration, session_factory) -> None:
    await registration.register(username="alice", password=PASSWORD, client_ip="a")
    with pytest.raises(DomainError) as pending:
        await registration.register(username="alice", password=PASSWORD, client_ip="b")
    assert pending.value.code == "USERNAME_TAKEN" and pending.value.status == 409
    assert "等待审核" in pending.value.message

    async with session_factory() as session:
        user = (await session.scalars(select(User).where(User.username == "alice"))).one()
        user.status = UserStatus.ACTIVE.value
        await session.commit()
    with pytest.raises(DomainError) as active:
        await registration.register(username="alice", password=PASSWORD, client_ip="c")
    assert active.value.code == "USERNAME_TAKEN"
    assert "已被使用" in active.value.message


async def test_login_distinguishes_pending_and_rejected_only_with_correct_password(
    registration, identity, session_factory
) -> None:
    """口令正确才告诉账号状态；不知道口令的人只会看到 401。"""
    await registration.register(username="alice", password=PASSWORD, client_ip="ip")
    with pytest.raises(DomainError) as wrong:
        await identity.login("alice", "wrong", "ip")
    assert wrong.value.code == "INVALID_CREDENTIALS" and wrong.value.status == 401
    with pytest.raises(DomainError) as pending:
        await identity.login("alice", PASSWORD, "ip")
    assert pending.value.code == "ACCOUNT_PENDING" and pending.value.status == 403

    async with session_factory() as session:
        user = (await session.scalars(select(User).where(User.username == "alice"))).one()
        user.status = UserStatus.REJECTED.value
        await session.commit()
    with pytest.raises(DomainError) as rejected:
        await identity.login("alice", PASSWORD, "ip")
    assert rejected.value.code == "ACCOUNT_REJECTED" and rejected.value.status == 403


async def test_registration_is_rate_limited_per_client(session_factory) -> None:
    """每个来源地址在一个窗口内最多提交 5 次，之后进入冷却。"""
    service = RegistrationService(
        session_factory,
        IdentityService(session_factory),
        rate_limiter=LoginRateLimiter(max_failures=5, window_seconds=300, cooldown_seconds=300),
    )
    for attempt in range(5):
        await service.register(username=f"user-{attempt}", password=PASSWORD, client_ip="10.0.0.1")
    with pytest.raises(DomainError) as exc:
        await service.register(username="user-99", password=PASSWORD, client_ip="10.0.0.1")
    assert exc.value.code == "RATE_LIMITED" and exc.value.status == 429
    # 换一个来源地址不受影响。
    await service.register(username="user-100", password=PASSWORD, client_ip="10.0.0.2")


# ── 审核 ──────────────────────────────────────────────────────────────────


async def test_approve_activates_account_into_the_approvers_workspace(
    registration, identity, session_factory
) -> None:
    admin_id, workspace_id = await _admin_workspace(session_factory)
    created = await registration.register(username="alice", password=PASSWORD, client_ip="ip")

    approved = await registration.approve(
        _admin_ctx(workspace_id, admin_id=admin_id), created.user_id
    )

    assert approved.status is UserStatus.ACTIVE
    assert approved.review_reason is None
    async with session_factory() as session:
        member = await session.get(WorkspaceMember, (workspace_id, created.user_id))
        assert member is not None and member.role == Role.USER.value
        assert (await _user_named(session_factory, "alice")).reviewed_by == admin_id
    login = await identity.login("alice", PASSWORD, "ip")
    assert login.user.user_id == created.user_id
    listed = await TenancyService(session_factory).list_workspaces(
        AuthPrincipal(user_id=created.user_id, auth_session_id=uuid.uuid4()), 20, None
    )
    assert [item.workspace_id for item in listed.items] == [workspace_id]
    assert listed.items[0].role is Role.USER


async def test_pending_accounts_are_listed_for_admins_only(registration, session_factory) -> None:
    admin_id, workspace_id = await _admin_workspace(session_factory)
    created = await registration.register(username="alice", password=PASSWORD, client_ip="ip")
    admin_ctx = _admin_ctx(workspace_id, admin_id=admin_id)

    pending = await registration.list_by_status(admin_ctx, UserStatus.PENDING)
    assert [item.user_id for item in pending] == [created.user_id]
    assert pending[0].status is UserStatus.PENDING
    # 已激活列表里只有管理员自己，没有待审账号。
    active = await registration.list_by_status(admin_ctx, UserStatus.ACTIVE)
    assert [item.user_id for item in active] == [admin_id]

    with pytest.raises(DomainError) as denied:
        await registration.list_by_status(_user_ctx(workspace_id), UserStatus.PENDING)
    assert denied.value.code == "FORBIDDEN"


async def test_review_requires_an_enabled_admin_of_the_workspace(
    registration, session_factory
) -> None:
    """审核人必须是该工作区启用的管理员；普通成员、别的身份都不行。"""
    admin_id, workspace_id = await _admin_workspace(session_factory)
    created = await registration.register(username="alice", password=PASSWORD, client_ip="ip")

    with pytest.raises(DomainError) as user_denied:
        await registration.approve(_user_ctx(workspace_id), created.user_id)
    assert user_denied.value.code == "FORBIDDEN"
    # 上下文自称管理员，但库里不是：以库为准。
    async with session_factory() as session:
        session.add(
            WorkspaceMember(workspace_id=workspace_id, user_id=uuid.uuid4(), role=Role.USER.value)
        )
        await session.commit()
    stranger = _admin_ctx(workspace_id, admin_id=uuid.uuid4())
    with pytest.raises(DomainError) as stranger_denied:
        await registration.approve(stranger, created.user_id)
    assert stranger_denied.value.code == "FORBIDDEN"

    async with session_factory() as session:
        admin_member = await session.get(WorkspaceMember, (workspace_id, admin_id))
        admin_member.enabled = False
        await session.commit()
    disabled = _admin_ctx(workspace_id, admin_id=admin_id)
    with pytest.raises(DomainError) as disabled_denied:
        await registration.approve(disabled, created.user_id)
    assert disabled_denied.value.code == "FORBIDDEN"
    # 待审账号没有被任何一次拒绝的调用改动。
    assert (await _user_named(session_factory, "alice")).status == UserStatus.PENDING.value


async def test_reject_records_reason_and_allows_registering_again(
    registration, identity, session_factory
) -> None:
    admin_id, workspace_id = await _admin_workspace(session_factory)
    admin_ctx = _admin_ctx(workspace_id, admin_id=admin_id)
    created = await registration.register(username="alice", password=PASSWORD, client_ip="ip")

    rejected = await registration.reject(admin_ctx, created.user_id, "不是本公司成员")
    assert rejected.status is UserStatus.REJECTED
    assert rejected.review_reason == "不是本公司成员"

    # 被拒绝的账号不能登录，也不能被再次审核。
    with pytest.raises(DomainError) as blocked:
        await identity.login("alice", PASSWORD, "ip")
    assert blocked.value.code == "ACCOUNT_REJECTED"
    with pytest.raises(DomainError) as not_pending:
        await registration.approve(admin_ctx, created.user_id)
    assert not_pending.value.code == "INVALID_STATE"

    # 重新提交注册：回到待审核，换上新口令，审核信息清空。
    again = await registration.register(username="alice", password=NEW_PASSWORD, client_ip="ip")
    assert again.status is UserStatus.PENDING and again.user_id == created.user_id
    user = await _user_named(session_factory, "alice")
    assert user.review_reason is None and user.reviewed_by is None

    await registration.approve(admin_ctx, created.user_id)
    assert (await identity.login("alice", NEW_PASSWORD, "ip")).user.username == "alice"
    with pytest.raises(DomainError):
        await identity.login("alice", PASSWORD, "ip")


async def test_review_of_unknown_or_processed_account(registration, session_factory) -> None:
    admin_id, workspace_id = await _admin_workspace(session_factory)
    admin_ctx = _admin_ctx(workspace_id, admin_id=admin_id)
    with pytest.raises(DomainError) as exc:
        await registration.approve(admin_ctx, uuid.uuid4())
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404
    with pytest.raises(DomainError) as exc:
        await registration.reject(admin_ctx, uuid.uuid4(), "no")
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404
    # 管理员自己是已激活账号，不在待审核状态。
    with pytest.raises(DomainError) as exc:
        await registration.approve(admin_ctx, admin_id)
    assert exc.value.code == "INVALID_STATE" and exc.value.status == 409


# ── 验证码建管理员 ────────────────────────────────────────────────────────


async def test_register_admin_with_correct_code_creates_workspace_and_session(
    registration, identity, session_factory
) -> None:
    login = await registration.register_admin(
        username="root",
        password=PASSWORD,
        workspace_name="Root Workspace",
        admin_code="secret-code",
        expected_code="secret-code",
        client_ip="ip",
    )
    assert login.user.username == "root"
    assert (await identity.resolve_session(login.session_token)) is not None
    async with session_factory() as session:
        member = (
            await session.scalars(
                select(WorkspaceMember).where(WorkspaceMember.user_id == login.user.user_id)
            )
        ).one()
        assert member.role == Role.WORKSPACE_ADMIN.value
        workspace = await session.get(Workspace, member.workspace_id)
        assert workspace.name == "Root Workspace"
    assert (await _user_named(session_factory, "root")).status == UserStatus.ACTIVE.value


async def test_register_admin_requires_the_configured_code(registration, session_factory) -> None:
    with pytest.raises(DomainError) as wrong:
        await registration.register_admin(
            username="root",
            password=PASSWORD,
            workspace_name="WS",
            admin_code="guess",
            expected_code="secret-code",
            client_ip="ip",
        )
    assert wrong.value.code == "ADMIN_CODE_INVALID" and wrong.value.status == 403
    # 验证码未配置：接口直接拒绝，不能因为「没配」就让任何人成为管理员。
    with pytest.raises(DomainError) as unconfigured:
        await registration.register_admin(
            username="root",
            password=PASSWORD,
            workspace_name="WS",
            admin_code="",
            expected_code="",
            client_ip="ip",
        )
    assert unconfigured.value.code == "FORBIDDEN"
    # 两次尝试都没有留下账号或工作区。
    assert await _user_named(session_factory, "root") is None
    async with session_factory() as session:
        assert (await session.scalars(select(Workspace))).first() is None


async def test_register_admin_rejects_taken_username(registration, session_factory) -> None:
    await registration.register_admin(
        username="root",
        password=PASSWORD,
        workspace_name="First",
        admin_code="secret-code",
        expected_code="secret-code",
        client_ip="ip",
    )
    with pytest.raises(DomainError) as exc:
        await registration.register_admin(
            username="root",
            password=PASSWORD,
            workspace_name="Second",
            admin_code="secret-code",
            expected_code="secret-code",
            client_ip="other",
        )
    assert exc.value.code == "USERNAME_TAKEN"
    async with session_factory() as session:
        assert len((await session.scalars(select(Workspace))).all()) == 1
