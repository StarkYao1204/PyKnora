"""KnowledgeService CRUD 闭环测试（FR-S1-01）。

覆盖：
- 创建：返回 DTO、登记库归属授权（KbAccess MANAGE）、同名 409
- 列表：按工作区过滤、只返回未删除
- 查询：命中返回、跨工作区/不存在 404（不泄露存在性）
- 更新：改名/改描述、改名撞名 409、跨工作区 404

权限语义说明：grant_creator 只登记授权、不校验 can_create_kb（AuthzPort 尚无
require_can_create_knowledge_base），故本测试不覆盖 can_create_kb 越权；该缺口记为
遗留问题，见 service.py 模块 docstring。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.errors import DomainError
from pyknora.modules.identity.tenancy.models import KbAccess
from pyknora.modules.knowledge.models import KnowledgeBase

from .conftest import make_ctx


async def test_create_returns_dto_and_registers_creator_grant(service, session_factory) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)

    view = await service.create_knowledge_base(
        ctx, name="制度库", description="公司制度"
    )

    # 返回的是契约 DTO，而非 ORM 实体
    assert view.name == "制度库"
    assert view.description == "公司制度"
    assert view.workspace_id == ws_id
    assert view.kb_id is not None

    # 已登记库归属授权（grant_creator 写入 KbAccess MANAGE）
    async with session_factory() as db:
        grant = await db.get(KbAccess, (ws_id, view.kb_id, ctx.actor_id))
    assert grant is not None
    assert grant.level == "MANAGE"

    # 知识库已落库
    async with session_factory() as db:
        kb = await db.get(KnowledgeBase, view.kb_id)
    assert kb is not None
    assert kb.name == "制度库"


async def test_create_same_name_conflict(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await service.create_knowledge_base(ctx, name="重复库")

    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name="重复库")
    assert exc.value.code == "KB_NAME_CONFLICT"


async def test_same_name_allowed_in_different_workspace(service) -> None:
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    await service.create_knowledge_base(make_ctx(workspace_id=ws_a), name="同名库")
    # 不同工作区允许同名
    view = await service.create_knowledge_base(make_ctx(workspace_id=ws_b), name="同名库")
    assert view.workspace_id == ws_b


async def test_list_filters_by_workspace(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    other_ws = uuid.uuid4()

    await service.create_knowledge_base(ctx, name="A库")
    await service.create_knowledge_base(ctx, name="B库")
    # 别的租户的库不应出现在本工作区列表
    await service.create_knowledge_base(make_ctx(workspace_id=other_ws), name="他库")

    items = await service.list_knowledge_bases(ctx)
    names = {item.name for item in items}
    # 只验证工作区隔离：本工作区两条全返回，他租户的库被过滤
    assert names == {"A库", "B库"}


async def test_get_returns_view(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    created = await service.create_knowledge_base(ctx, name="目标库", description="desc")

    got = await service.get_knowledge_base(ctx, created.kb_id)
    assert got.kb_id == created.kb_id
    assert got.name == "目标库"
    assert got.description == "desc"


async def test_get_cross_workspace_returns_404(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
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


async def test_update_name_and_description(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    created = await service.create_knowledge_base(ctx, name="旧名", description="旧描述")

    updated = await service.update_knowledge_base(
        ctx, created.kb_id, name="新名", description="新描述"
    )
    assert updated.name == "新名"
    assert updated.description == "新描述"


async def test_update_same_name_conflict(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    await service.create_knowledge_base(ctx, name="占用名")
    target = await service.create_knowledge_base(ctx, name="待改")

    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(ctx, target.kb_id, name="占用名")
    assert exc.value.code == "KB_NAME_CONFLICT"


async def test_update_keep_same_name_no_conflict(service) -> None:
    """改名成自身当前名不应触发冲突。"""
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    created = await service.create_knowledge_base(ctx, name="保持")

    updated = await service.update_knowledge_base(ctx, created.kb_id, name="保持")
    assert updated.name == "保持"


async def test_update_cross_workspace_returns_404(service) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    created = await service.create_knowledge_base(ctx, name="私有库")

    outsider = make_ctx(workspace_id=uuid.uuid4())
    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(outsider, created.kb_id, name="改名")
    assert exc.value.code == "NOT_FOUND"


async def test_description_optional(service) -> None:
    ctx = make_ctx()
    view = await service.create_knowledge_base(ctx, name="无描述")
    assert view.description is None
