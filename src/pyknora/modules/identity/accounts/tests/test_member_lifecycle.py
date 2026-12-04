"""HTTP coverage for workspace access and password lifecycle."""

import uuid
from dataclasses import dataclass

import pytest
from httpx import ASGITransport, AsyncClient

from pyknora.contracts.enums import GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember

OLD_PASSWORD = "legacy"
NEW_PASSWORD = "a replacement password"


@dataclass(frozen=True)
class WorkspaceSeed:
    """一个账号只属一个工作区：两个工作区各有自己的管理员与成员。"""

    first: uuid.UUID
    second: uuid.UUID
    administrator: uuid.UUID
    member: uuid.UUID
    second_administrator: uuid.UUID
    second_member: uuid.UUID


@pytest.fixture
async def workspaces(session_factory, create_user):
    seed = WorkspaceSeed(
        first=uuid.uuid4(),
        second=uuid.uuid4(),
        administrator=await create_user("admin", OLD_PASSWORD, with_membership=False),
        member=await create_user("member", OLD_PASSWORD, with_membership=False),
        second_administrator=await create_user("second-admin", OLD_PASSWORD, with_membership=False),
        second_member=await create_user("second-member", OLD_PASSWORD, with_membership=False),
    )
    async with session_factory.begin() as session:
        session.add_all(
            [
                Workspace(workspace_id=seed.first, name="First"),
                Workspace(workspace_id=seed.second, name="Second"),
            ]
        )
        await session.flush()
        for workspace_id, user_id, role in (
            (seed.first, seed.administrator, Role.WORKSPACE_ADMIN),
            (seed.first, seed.member, Role.USER),
            (seed.second, seed.second_administrator, Role.WORKSPACE_ADMIN),
            (seed.second, seed.second_member, Role.USER),
        ):
            session.add(
                WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role.value)
            )
    return seed


async def test_suspend_and_restore_member(app, client, workspaces, login_as) -> None:
    admin_headers = await login_as(client, "admin", OLD_PASSWORD)
    first = f"/api/v1/workspaces/{workspaces.first}"
    second = f"/api/v1/workspaces/{workspaces.second}"
    access = f"{first}/members/{workspaces.member}/access"
    members = f"{first}/members"
    authz = app.state.container.authz
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as member_client:
        member_headers = await login_as(member_client, "member", OLD_PASSWORD)
        token = member_client.cookies.get(app.state.settings.session_cookie_name)
        principal = await app.state.container.identity.resolve_session(token)
        ctx = await authz.resolve(principal, workspaces.first, uuid.uuid4())
        assert ctx.role == Role.USER
        assert (await member_client.get(first)).status_code == 200
        assert (
            await member_client.put(access, json={"enabled": False}, headers=member_headers)
        ).status_code == 403
        assert (await client.put(access, json={"enabled": False})).status_code == 403
        assert (
            await client.put(access, json={"enabled": "false"}, headers=admin_headers)
        ).status_code == 422
        # 管理员不能停用自己：工作区必须至少保留一位启用的管理员。
        admin_access = f"{first}/members/{workspaces.administrator}/access"
        blocked = await client.put(admin_access, json={"enabled": False}, headers=admin_headers)
        assert blocked.status_code == 409
        # 另一个工作区的管理员管不了这里。
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as other_admin:
            other_headers = await login_as(other_admin, "second-admin", OLD_PASSWORD)
            assert (
                await other_admin.put(access, json={"enabled": False}, headers=other_headers)
            ).status_code == 403
            assert (await other_admin.get(members, headers=other_headers)).status_code == 403

        suspended = await client.put(access, json={"enabled": False}, headers=admin_headers)
        assert suspended.status_code == 200
        assert suspended.json()["data"]["enabled"] is False
        # 停用后：工作区内的访问立刻被拒，但账号本身还在（仍可读 /auth/me）。
        assert (await member_client.get(first)).status_code == 403
        assert (await member_client.get(second)).status_code == 403
        assert (await member_client.get("/api/v1/auth/me")).status_code == 200
        available = (await member_client.get("/api/v1/workspaces")).json()["data"]["items"]
        assert available == []
        managed = (await client.get(members, headers=admin_headers)).json()["data"]["items"]
        assert any(
            item["user"]["user_id"] == str(workspaces.member) and not item["enabled"]
            for item in managed
        )
        with pytest.raises(DomainError, match="无权访问"):
            await authz.require_kbs(ctx, [uuid.uuid4()], GrantLevel.READ)
        with pytest.raises(DomainError, match="无权访问"):
            await authz.recheck_actor(
                workspaces.first, workspaces.member, [uuid.uuid4()], GrantLevel.READ
            )

        restored = await client.put(access, json={"enabled": True}, headers=admin_headers)
        assert restored.status_code == 200
        assert restored.json()["data"]["enabled"] is True
        assert restored.json()["data"]["role"] == Role.USER.value
        assert (await member_client.get(first)).status_code == 200


async def test_remove_member_is_a_reversible_disable(app, client, workspaces, login_as) -> None:
    admin_headers = await login_as(client, "admin", OLD_PASSWORD)
    first = f"/api/v1/workspaces/{workspaces.first}"
    removed = await client.delete(f"{first}/members/{workspaces.member}", headers=admin_headers)
    assert removed.status_code == 200
    assert removed.json()["data"]["enabled"] is False
    # 移除最后一个管理员被拒绝。
    last = await client.delete(f"{first}/members/{workspaces.administrator}", headers=admin_headers)
    assert last.status_code == 409
    # 恢复。
    restored = await client.put(
        f"{first}/members/{workspaces.member}/access",
        json={"enabled": True},
        headers=admin_headers,
    )
    assert restored.status_code == 200 and restored.json()["data"]["enabled"] is True


async def test_change_password_revokes_other_sessions(app, client, create_user, login_as) -> None:
    await create_user("member", OLD_PASSWORD)
    path = "/api/v1/auth/change-password"
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other_device,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as new_device,
    ):
        headers = await login_as(client, "member", OLD_PASSWORD)
        await login_as(other_device, "member", OLD_PASSWORD)
        body = {"current_password": OLD_PASSWORD, "new_password": NEW_PASSWORD}
        assert (await new_device.post(path, json=body)).status_code == 401
        assert (await client.post(path, json=body)).status_code == 403
        wrong = await client.post(path, json={**body, "current_password": "wrong"}, headers=headers)
        assert wrong.status_code == 401
        assert (await client.post(path, json=body, headers=headers)).json()["data"] == {"ok": True}
        # 当前会话保留，其他已登录会话立即失效。
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        assert (await other_device.get("/api/v1/auth/me")).status_code == 401
        await login_as(new_device, "member", OLD_PASSWORD, expected_status=401)
        await login_as(new_device, "member", NEW_PASSWORD)


async def test_admin_resets_member_password_and_revokes_sessions(
    app, client, workspaces, login_as
) -> None:
    headers = await login_as(client, "admin", OLD_PASSWORD)
    first = f"/api/v1/workspaces/{workspaces.first}"
    path = f"{first}/members/{workspaces.member}/reset-password"
    body = {"new_password": NEW_PASSWORD}
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as device,
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as second_device,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as new_device,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other_admin,
    ):
        member_headers = await login_as(device, "member", OLD_PASSWORD)
        await login_as(second_device, "member", OLD_PASSWORD)
        # 普通成员不能重置任何人的口令。
        assert (await device.post(path, json=body, headers=member_headers)).status_code == 403
        assert (await client.post(path, json=body)).status_code == 403
        # 不在本工作区的账号按不存在处理。
        unknown = await client.post(
            f"{first}/members/{uuid.uuid4()}/reset-password", json=body, headers=headers
        )
        assert unknown.status_code == 404
        # 另一个工作区的成员对本工作区而言也是「不存在」，不是 403（不泄露它属于谁）。
        outsider = await client.post(
            f"{first}/members/{workspaces.second_member}/reset-password", json=body, headers=headers
        )
        assert outsider.status_code == 404
        # 别的工作区的管理员在这里没有权限。
        other_headers = await login_as(other_admin, "second-admin", OLD_PASSWORD)
        assert (await other_admin.post(path, json=body, headers=other_headers)).status_code == 403
        await login_as(new_device, "member", OLD_PASSWORD)

        changed = await client.post(path, json=body, headers=headers)
        assert changed.status_code == 200
        assert changed.json()["data"] == {"ok": True}
        # 管理员重置口令后，该成员所有旧会话立即失效；新登录必须用新口令。
        assert (await device.get("/api/v1/auth/me")).status_code == 401
        assert (await second_device.get("/api/v1/auth/me")).status_code == 401
        await login_as(new_device, "member", OLD_PASSWORD, expected_status=401)
        await login_as(new_device, "member", NEW_PASSWORD)
