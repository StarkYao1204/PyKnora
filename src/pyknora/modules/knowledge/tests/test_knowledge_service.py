"""KnowledgeService CRUD 闭环测试（FR-S1-01）。

覆盖：
- 创建：返回 DTO、登记库归属授权（MANAGE）、同名 409、无建库权限成员被拒
- 列表：按工作区过滤
- 查询：命中返回、跨工作区/不存在 404（不泄露存在性）
- 更新：改名/改描述、改名撞名 409、跨工作区 404

授权依赖用 devtools 的 FakeAuthzPort（符合 AuthzPort 契约，grant_creator 会校验
成员 can_create_kb 并登记 MANAGE 授权）；不 import identity 模块，跨模块协作仅经
contracts 端口与类型。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.modules.knowledge.models import KnowledgeBase

from .conftest import make_ctx


async def _register(authz, ctx, *, can_create_kb: bool = True) -> None:
    """在 FakeAuthzPort 中登记成员，使 grant_creator 放行（或拒绝）。"""
    authz.set_member(ctx.workspace_id, ctx.actor_id, ctx.role, can_create_kb=can_create_kb)


async def test_create_returns_dto_and_registers_creator_grant(
    service, authz, session_factory
) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)

    view = await service.create_knowledge_base(ctx, name="制度库", description="公司制度")

    # 返回的是契约 DTO，而非 ORM 实体
    assert view.name == "制度库"
    assert view.description == "公司制度"
    assert view.workspace_id == ws_id
    assert view.kb_id is not None

    # 已登记库归属授权（grant_creator 写入 MANAGE 授权）
    grants = authz.list_workspace_grants(ws_id, view.kb_id)
    assert len(grants) == 1
    assert grants[0].user_id == ctx.actor_id
    assert grants[0].level == GrantLevel.MANAGE

    # 知识库已落库
    async with session_factory() as db:
        kb = await db.get(KnowledgeBase, view.kb_id)
    assert kb is not None
    assert kb.name == "制度库"


async def test_create_same_name_conflict(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    await service.create_knowledge_base(ctx, name="重复库")

    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name="重复库")
    assert exc.value.code == "KB_NAME_CONFLICT"


async def test_create_denied_when_member_cannot_create_kb(service, authz) -> None:
    """无建库权限的成员应被 grant_creator 拒绝（FORBIDDEN）。"""
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id, role=Role.CONTRIBUTOR)
    await _register(authz, ctx, can_create_kb=False)

    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name="越权库")
    assert exc.value.code == "FORBIDDEN"


async def test_same_name_allowed_in_different_workspace(service, authz) -> None:
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    ctx_a = make_ctx(workspace_id=ws_a)
    ctx_b = make_ctx(workspace_id=ws_b)
    await _register(authz, ctx_a)
    await _register(authz, ctx_b)
    await service.create_knowledge_base(ctx_a, name="同名库")
    # 不同工作区允许同名
    view = await service.create_knowledge_base(ctx_b, name="同名库")
    assert view.workspace_id == ws_b


async def test_list_filters_by_workspace(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    other_ws = uuid.uuid4()
    other_ctx = make_ctx(workspace_id=other_ws)
    await _register(authz, ctx)
    await _register(authz, other_ctx)

    await service.create_knowledge_base(ctx, name="A库")
    await service.create_knowledge_base(ctx, name="B库")
    # 别的租户的库不应出现在本工作区列表
    await service.create_knowledge_base(other_ctx, name="他库")

    items = await service.list_knowledge_bases(ctx)
    names = {item.name for item in items}
    assert names == {"A库", "B库"}


async def test_get_returns_view(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="目标库", description="desc")

    got = await service.get_knowledge_base(ctx, created.kb_id)
    assert got.kb_id == created.kb_id
    assert got.name == "目标库"
    assert got.description == "desc"


async def test_get_cross_workspace_returns_404(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="私有库")

    # 别的租户以同 kb_id 查询，应 404 而非泄露存在性
    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(outsider, created.kb_id)
    assert exc.value.code == "NOT_FOUND"


async def test_get_missing_returns_404(service) -> None:
    ctx = make_ctx()
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(ctx, uuid.uuid4())
    assert exc.value.code == "NOT_FOUND"


async def test_update_name_and_description(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="旧名", description="旧描述")

    updated = await service.update_knowledge_base(
        ctx, created.kb_id, name="新名", description="新描述"
    )
    assert updated.name == "新名"
    assert updated.description == "新描述"


async def test_update_same_name_conflict(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    await service.create_knowledge_base(ctx, name="占用名")
    target = await service.create_knowledge_base(ctx, name="待改")

    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(ctx, target.kb_id, name="占用名")
    assert exc.value.code == "KB_NAME_CONFLICT"


async def test_update_keep_same_name_no_conflict(service, authz) -> None:
    """改名成自身当前名不应触发冲突。"""
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="保持")

    updated = await service.update_knowledge_base(ctx, created.kb_id, name="保持")
    assert updated.name == "保持"


async def test_update_cross_workspace_returns_404(service, authz) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="私有库")

    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(outsider, created.kb_id, name="改名")
    assert exc.value.code == "NOT_FOUND"


async def test_description_optional(service, authz) -> None:
    ctx = make_ctx()
    await _register(authz, ctx)
    view = await service.create_knowledge_base(ctx, name="无描述")
    assert view.description is None
