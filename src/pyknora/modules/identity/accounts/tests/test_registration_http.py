"""自助注册、审核与验证码建管理员：HTTP 层。"""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from pyknora.modules.identity.accounts.tests.conftest import ADMIN_CODE

PASSWORD = "a long enough password"
ADMIN = {"username": "root.admin", "password": PASSWORD, "workspace_name": "Review WS"}


async def _csrf(client) -> dict[str, str]:
    token = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token}


async def _register(client, username: str) -> int:
    response = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": PASSWORD},
        headers=await _csrf(client),
    )
    return response.status_code


async def _register_admin(client, code: str = ADMIN_CODE):
    return await client.post(
        "/api/v1/auth/register-admin",
        json={**ADMIN, "admin_code": code},
        headers=await _csrf(client),
    )


async def test_register_requires_csrf_and_valid_input(client) -> None:
    body = {"username": "new.user", "password": PASSWORD, "display_name": "New"}
    assert (await client.post("/api/v1/auth/register", json=body)).status_code == 403
    headers = await _csrf(client)
    created = await client.post("/api/v1/auth/register", json=body, headers=headers)
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["username"] == "new.user" and data["status"] == "PENDING"
    # 口令策略、用户名规则与「不接受多余字段」都在入参层拦住。
    for invalid in (
        {**body, "username": "ab", "password": PASSWORD},
        {**body, "username": "bad name!", "password": PASSWORD},
        {**body, "username": "ok.user", "password": "too-short"},
        {**body, "username": "other.user", "role": "WORKSPACE_ADMIN"},
    ):
        assert (
            await client.post("/api/v1/auth/register", json=invalid, headers=headers)
        ).status_code == 422
    assert (await _register(client, "new.user")) == 409


async def test_register_rate_limit_survives_business_failures(app, client) -> None:
    """业务失败（用户名冲突）不能回滚限流计数：连续尝试最终 429。"""
    headers = await _csrf(client)
    body = {"username": "rate.user", "password": PASSWORD, "display_name": "Rate"}
    assert (
        await client.post("/api/v1/auth/register", json=body, headers=headers)
    ).status_code == 201
    limit = app.state.settings.register_rate_limit_max
    statuses = []
    for _ in range(limit + 1):
        response = await client.post("/api/v1/auth/register", json=body, headers=headers)
        statuses.append(response.status_code)
    assert statuses[-1] == 429
    assert 409 in statuses


async def test_register_admin_checks_the_code(client) -> None:
    wrong = await _register_admin(client, code="nope")
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "ADMIN_CODE_INVALID"
    # 含非 ASCII 字符的验证码：compare_digest 对 str 会抛 TypeError，应按字节比较后同样返回 403。
    unicode_code = await _register_admin(client, code="中文验证码")
    assert unicode_code.status_code == 403, unicode_code.text
    assert unicode_code.json()["error"]["code"] == "ADMIN_CODE_INVALID"
    created = await _register_admin(client)
    assert created.status_code == 201, created.text
    assert created.json()["data"]["user"]["username"] == "root.admin"
    workspaces = (await client.get("/api/v1/workspaces")).json()["data"]["items"]
    assert [item["name"] for item in workspaces] == ["Review WS"]
    assert workspaces[0]["role"] == "WORKSPACE_ADMIN"


async def test_full_review_flow(app, client, login_as) -> None:
    assert await _register(client, "applicant") == 201
    await login_as(client, "applicant", PASSWORD, expected_status=403)

    created = await _register_admin(client)
    admin_headers = {"X-CSRF-Token": created.json()["data"]["csrf_token"]}
    workspace_id = (await client.get("/api/v1/workspaces")).json()["data"]["items"][0][
        "workspace_id"
    ]
    base = f"/api/v1/workspaces/{workspace_id}/registrations"

    pending = await client.get(base, headers=admin_headers)
    assert pending.status_code == 200, pending.text
    assert [item["username"] for item in pending.json()["data"]] == ["applicant"]
    applicant_id = pending.json()["data"][0]["user_id"]

    # 审核接口要 CSRF；没有就 403。
    assert (await client.post(f"{base}/{applicant_id}/approve")).status_code == 403
    approved = await client.post(f"{base}/{applicant_id}/approve", headers=admin_headers)
    assert approved.status_code == 200 and approved.json()["data"]["status"] == "ACTIVE"

    # 普通用户不能查看待审列表，也不能审核别人（用独立的客户端，不顶掉管理员的会话）。
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as applicant:
        applicant_headers = await login_as(applicant, "applicant", PASSWORD)
        assert (await applicant.get(base, headers=applicant_headers)).status_code == 403
        assert await _register(applicant, "second.applicant") == 201
        second_id = (await client.get(base, headers=admin_headers)).json()["data"][0]["user_id"]
        assert (
            await applicant.post(f"{base}/{second_id}/approve", headers=applicant_headers)
        ).status_code == 403

    # 管理员拒绝第二个申请人。
    rejected = await client.post(
        f"{base}/{second_id}/reject", json={"reason": "资料不全"}, headers=admin_headers
    )
    assert rejected.status_code == 200
    assert rejected.json()["data"]["status"] == "REJECTED"
    assert rejected.json()["data"]["review_reason"] == "资料不全"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as rejected_client:
        await login_as(rejected_client, "second.applicant", PASSWORD, expected_status=403)
    # 重复审核一个已处理的账号：409；不存在的账号：404。
    assert (
        await client.post(f"{base}/{second_id}/approve", headers=admin_headers)
    ).status_code == 409
    unknown = "00000000-0000-4000-8000-000000000000"
    assert (
        await client.post(f"{base}/{unknown}/approve", headers=admin_headers)
    ).status_code == 404
    # 审核后的申请人只加入了审核人的工作区。
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as applicant:
        await login_as(applicant, "applicant", PASSWORD)
        mine = (await applicant.get("/api/v1/workspaces")).json()["data"]["items"]
    assert [item["workspace_id"] for item in mine] == [workspace_id]
    assert mine[0]["role"] == "USER"
