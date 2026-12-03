"""HTTP coverage for creating an account in an administrator's workspace."""

import uuid

from pyknora.contracts.enums import Role
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember


async def test_create_workspace_user(client, session_factory, create_user, login_as) -> None:
    administrator_id = await create_user()
    workspace_id, other_workspace_id = uuid.uuid4(), uuid.uuid4()
    async with session_factory() as session:
        session.add_all(
            [
                Workspace(workspace_id=workspace_id, name="Current"),
                Workspace(workspace_id=other_workspace_id, name="Other"),
            ]
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_id=workspace_id,
                user_id=administrator_id,
                role=Role.WORKSPACE_ADMIN.value,
            )
        )
        await session.commit()

    path = f"/api/v1/workspaces/{workspace_id}/members/create-user"
    password = "a" * 64
    body = {"username": "  New-User  ", "password": password, "role": "CONTRIBUTOR"}
    assert (await client.post(path, json=body)).status_code == 401
    headers = await login_as(client, "alice", "secret")

    other_path = f"/api/v1/workspaces/{other_workspace_id}/members/create-user"
    assert (await client.post(other_path, json=body, headers=headers)).status_code == 403
    assert (await client.post(path, json=body)).status_code == 403
    for length in (14, 65):
        invalid = await client.post(path, json={**body, "password": "a" * length}, headers=headers)
        assert invalid.status_code == 422

    response = await client.post(path, json=body, headers=headers)
    assert response.status_code == 201
    member = response.json()["data"]
    assert member["workspace_id"] == str(workspace_id)
    assert member["role"] == "CONTRIBUTOR"
    assert member["enabled"] is True
    assert member["user"]["username"] == "new-user"
    assert member["user"]["display_name"] == "new-user"
    assert password not in response.text
    assert (await client.post(path, json=body, headers=headers)).status_code == 409

    member_headers = await login_as(client, "new-user", password)
    workspaces = (await client.get("/api/v1/workspaces")).json()["data"]["items"]
    assert [workspace["workspace_id"] for workspace in workspaces] == [str(workspace_id)]
    assert (await client.post(path, json=body, headers=member_headers)).status_code == 403
