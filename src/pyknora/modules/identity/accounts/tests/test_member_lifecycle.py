"""HTTP coverage for workspace access and password lifecycle."""

import uuid
from dataclasses import dataclass

import pytest
from httpx import ASGITransport, AsyncClient

from pyknora.contracts.enums import GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.tenancy.models import KbAccess, Workspace, WorkspaceMember

OLD_PASSWORD = "legacy"
NEW_PASSWORD = "a replacement password"


@dataclass(frozen=True)
class WorkspaceSeed:
    first: uuid.UUID
    second: uuid.UUID
    administrator: uuid.UUID
    shared_member: uuid.UUID
    local_member: uuid.UUID
    kb: uuid.UUID


@pytest.fixture
async def workspaces(session_factory, create_user):
    seed = WorkspaceSeed(
        first=uuid.uuid4(),
        second=uuid.uuid4(),
        administrator=await create_user("admin", OLD_PASSWORD),
        shared_member=await create_user("shared-member", OLD_PASSWORD),
        local_member=await create_user("local-member", OLD_PASSWORD),
        kb=uuid.uuid4(),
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
            (seed.first, seed.shared_member, Role.CONTRIBUTOR),
            (seed.second, seed.shared_member, Role.KNOWLEDGE_USER),
            (seed.first, seed.local_member, Role.KNOWLEDGE_USER),
        ):
            session.add(
                WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role.value)
            )
        session.add(
            KbAccess(
                workspace_id=seed.first, user_id=seed.shared_member, kb_id=seed.kb, level="READ"
            )
        )
    return seed


async def test_suspend_and_restore_member(app, client, workspaces, login_as) -> None:
    admin_headers = await login_as(client, "admin", OLD_PASSWORD)
    first = f"/api/v1/workspaces/{workspaces.first}"
    second = f"/api/v1/workspaces/{workspaces.second}"
    access = f"{first}/members/{workspaces.shared_member}/access"
    kb = f"{first}/retrieval/knowledge-bases/{workspaces.kb}/generations"
    authz = app.state.container.authz
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as member:
        member_headers = await login_as(member, "shared-member", OLD_PASSWORD)
        token = member.cookies.get(app.state.settings.session_cookie_name)
        principal = await app.state.container.identity.resolve_session(token)
        ctx = await authz.resolve(principal, workspaces.first, uuid.uuid4())
        assert (await member.get(kb)).status_code == 200
        assert (
            await member.put(access, json={"enabled": False}, headers=member_headers)
        ).status_code == 403
        assert (await client.put(access, json={"enabled": False})).status_code == 403
        assert (
            await client.put(access, json={"enabled": "false"}, headers=admin_headers)
        ).status_code == 422
        admin_access = f"{first}/members/{workspaces.administrator}/access"
        blocked = await client.put(admin_access, json={"enabled": False}, headers=admin_headers)
        assert blocked.status_code == 409

        suspended = await client.put(access, json={"enabled": False}, headers=admin_headers)
        assert suspended.status_code == 200
        assert suspended.json()["data"]["enabled"] is False
        assert (await member.get(first)).status_code == 403
        assert (await member.get(kb)).status_code == 403
        assert (await member.get(second)).status_code == 200
        assert (await member.get("/api/v1/auth/me")).status_code == 200
        available = (await member.get("/api/v1/workspaces")).json()["data"]["items"]
        assert [item["workspace_id"] for item in available] == [str(workspaces.second)]
        managed = (await client.get(f"{first}/members")).json()["data"]["items"]
        assert any(
            item["user"]["user_id"] == str(workspaces.shared_member) and not item["enabled"]
            for item in managed
        )
        with pytest.raises(DomainError, match="无权访问"):
            await authz.require_kbs(ctx, [workspaces.kb], GrantLevel.READ)
        with pytest.raises(DomainError, match="无权访问"):
            await authz.recheck_actor(
                workspaces.first, workspaces.shared_member, [workspaces.kb], GrantLevel.READ
            )

        restored = await client.put(access, json={"enabled": True}, headers=admin_headers)
        assert restored.status_code == 200
        assert restored.json()["data"]["enabled"] is True
        assert restored.json()["data"]["role"] == Role.CONTRIBUTOR.value
        assert (await member.get(kb)).status_code == 200


async def test_self_change_keeps_existing_sessions(app, client, create_user, login_as) -> None:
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
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        assert (await other_device.get("/api/v1/auth/me")).status_code == 200
        await login_as(new_device, "member", OLD_PASSWORD, expected_status=401)
        await login_as(new_device, "member", NEW_PASSWORD)


async def test_reset_is_workspace_scoped_and_keeps_sessions(
    app, client, workspaces, login_as
) -> None:
    headers = await login_as(client, "admin", OLD_PASSWORD)
    first = f"/api/v1/workspaces/{workspaces.first}/members"
    second = f"/api/v1/workspaces/{workspaces.second}/members"
    path = f"{first}/{workspaces.local_member}/reset-password"
    body = {"new_password": NEW_PASSWORD}
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as device,
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as second_device,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as new_device,
    ):
        member_headers = await login_as(device, "local-member", OLD_PASSWORD)
        await login_as(second_device, "local-member", OLD_PASSWORD)
        assert (await device.post(path, json=body, headers=member_headers)).status_code == 403
        assert (await client.post(path, json=body)).status_code == 403
        unknown = await client.post(
            f"{first}/{uuid.uuid4()}/reset-password", json=body, headers=headers
        )
        assert unknown.status_code == 404
        denied = await client.post(
            f"{second}/{workspaces.shared_member}/reset-password", json=body, headers=headers
        )
        assert denied.status_code == 403
        shared = await client.post(
            f"{first}/{workspaces.shared_member}/reset-password", json=body, headers=headers
        )
        assert shared.status_code == 403
        assert shared.json()["error"]["code"] == "FORBIDDEN"
        await login_as(new_device, "shared-member", OLD_PASSWORD)

        changed = await client.post(path, json=body, headers=headers)
        assert changed.status_code == 200
        assert changed.json()["data"] == {"ok": True}
        assert (await device.get("/api/v1/auth/me")).status_code == 200
        assert (await second_device.get("/api/v1/auth/me")).status_code == 200
        await login_as(new_device, "local-member", OLD_PASSWORD, expected_status=401)
        await login_as(new_device, "local-member", NEW_PASSWORD)
