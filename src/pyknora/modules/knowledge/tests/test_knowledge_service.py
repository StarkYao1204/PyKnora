"""KnowledgeService CRUD 闭环测试（FR-S1-01）。

覆盖：
- 创建：返回 DTO、同名 409、普通用户不能建库
- 列表：按工作区过滤
- 查询：命中返回、跨工作区 403、不存在 404、无成员关系 403
- 更新：改名 / 改描述、改名撞名 409、普通用户不能改库、他库越权 403

授权依赖用 devtools 的 FakeAuthzPort（符合 AuthzPort 契约）；不 import identity 模块，
跨模块协作仅经 contracts 端口与类型。
"""

from __future__ import annotations

import uuid

import pytest

from pyknora.contracts.enums import Role
from pyknora.contracts.errors import DomainError
from pyknora.modules.knowledge.models import KnowledgeBase

from .conftest import make_ctx


def _register(authz, ctx) -> None:
    """在 FakeAuthzPort 中登记成员（管理员或普通用户）。"""
    authz.set_member(ctx.workspace_id, ctx.actor_id, ctx.role)


async def test_create_returns_dto_and_persists(service, authz, session_factory) -> None:
    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id)
    _register(authz, ctx)

    view = await service.create_knowledge_base(ctx, name="制度库", description="公司制度")

    # 返回的是契约 DTO，而非 ORM 实体
    assert view.name == "制度库"
    assert view.description == "公司制度"
    assert view.workspace_id == ws_id
    assert view.kb_id is not None

    # 知识库已落库
    async with session_factory() as db:
        kb = await db.get(KnowledgeBase, view.kb_id)
    assert kb is not None
    assert kb.name == "制度库"


async def test_create_same_name_conflict(service, authz) -> None:
    ctx = make_ctx()
    _register(authz, ctx)
    await service.create_knowledge_base(ctx, name="重复库")

    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name="重复库")
    assert exc.value.code == "KB_NAME_CONFLICT" and exc.value.status == 409


async def test_create_denied_for_user(service, authz) -> None:
    """建库仅管理员：普通用户被拒（FORBIDDEN）。"""
    ctx = make_ctx(role=Role.USER)
    _register(authz, ctx)

    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name="越权库")
    assert exc.value.code == "FORBIDDEN"


async def test_create_denied_for_non_member(service, authz) -> None:
    ctx = make_ctx()  # 没有登记成员关系
    with pytest.raises(DomainError) as exc:
        await service.create_knowledge_base(ctx, name=" outsider 库")
    assert exc.value.code == "FORBIDDEN"


async def test_same_name_allowed_in_different_workspace(service, authz) -> None:
    ctx_a = make_ctx()
    ctx_b = make_ctx()
    _register(authz, ctx_a)
    _register(authz, ctx_b)
    await service.create_knowledge_base(ctx_a, name="同名库")
    # 不同工作区允许同名
    view = await service.create_knowledge_base(ctx_b, name="同名库")
    assert view.workspace_id == ctx_b.workspace_id


async def test_list_filters_by_workspace(service, authz) -> None:
    ctx = make_ctx()
    other_ctx = make_ctx()
    _register(authz, ctx)
    _register(authz, other_ctx)

    await service.create_knowledge_base(ctx, name="A库")
    # 每个用户一个个人库：第二本库归属另一个成员。
    await service.create_knowledge_base(ctx, name="B库", owner_user_id=uuid.uuid4())
    # 别的租户的库不应出现在本工作区列表
    await service.create_knowledge_base(other_ctx, name="他库")

    items = await service.list_knowledge_bases(ctx)
    assert {item.name for item in items} == {"A库", "B库"}


async def test_user_only_sees_own_personal_kb(service, authz) -> None:
    """普通用户只看到自己的个人库；管理员列出工作区全部用户库。"""
    admin = make_ctx()
    user = make_ctx(workspace_id=admin.workspace_id, role=Role.USER)
    _register(authz, admin)
    _register(authz, user)
    await service.create_knowledge_base(admin, name="管理员库")
    await service.create_knowledge_base(admin, name="用户库", owner_user_id=user.actor_id)

    assert [item.name for item in await service.list_knowledge_bases(user)] == ["用户库"]
    assert {item.name for item in await service.list_knowledge_bases(admin)} == {
        "管理员库",
        "用户库",
    }


async def test_get_returns_view(service, authz) -> None:
    ctx = make_ctx()
    _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="目标库", description="desc")
    # 库登记进 FakeAuthzPort（真实装配里由数据库承担）。
    authz.register_kb(ctx.workspace_id, created.kb_id)

    got = await service.get_knowledge_base(ctx, created.kb_id)
    assert got.kb_id == created.kb_id
    assert got.name == "目标库"
    assert got.description == "desc"


async def test_get_cross_workspace_is_forbidden(service, authz) -> None:
    """别的租户的库对非成员而言是越权：403，不泄露它属于谁。"""
    ctx = make_ctx()
    _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="私有库")
    authz.register_kb(ctx.workspace_id, created.kb_id)

    outsider = make_ctx()
    _register(authz, outsider)
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(outsider, created.kb_id)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_get_missing_returns_404(service, authz) -> None:
    ctx = make_ctx()
    _register(authz, ctx)
    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(ctx, uuid.uuid4())
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


async def test_get_requires_membership(service, authz) -> None:
    """库详情也要过鉴权：没有成员关系 → 403。"""
    ctx = make_ctx()
    _register(authz, ctx)
    created = await service.create_knowledge_base(ctx, name="成员库")

    with pytest.raises(DomainError) as exc:
        await service.get_knowledge_base(make_ctx(), created.kb_id)
    assert exc.value.code == "FORBIDDEN"


async def test_update_name_and_description(service, authz, make_kb) -> None:
    ctx = make_ctx()
    _register(authz, ctx)
    created = await make_kb(ctx, name="旧名")

    updated = await service.update_knowledge_base(
        ctx, created.kb_id, name="新名", description="新描述"
    )
    assert updated.name == "新名"
    assert updated.description == "新描述"


async def test_rename_does_not_require_global_unique_name(service, authz, make_kb) -> None:
    """名称不再全工作区唯一：不同用户的个人库可以重名。"""
    ctx = make_ctx()
    _register(authz, ctx)
    await make_kb(ctx, name="占用名")
    other_owner = uuid.uuid4()
    target = await service.create_knowledge_base(ctx, name="待改", owner_user_id=other_owner)
    authz.register_kb(ctx.workspace_id, target.kb_id)

    updated = await service.update_knowledge_base(ctx, target.kb_id, name="占用名")
    assert updated.name == "占用名"


async def test_update_keep_same_name_no_conflict(service, authz, make_kb) -> None:
    """改名成自身当前名不应触发冲突。"""
    ctx = make_ctx()
    _register(authz, ctx)
    created = await make_kb(ctx, name="保持")

    updated = await service.update_knowledge_base(ctx, created.kb_id, name="保持")
    assert updated.name == "保持"


async def test_update_denied_for_user(service, authz, make_kb) -> None:
    """改库仅管理员。"""
    admin = make_ctx()
    user = make_ctx(workspace_id=admin.workspace_id, role=Role.USER)
    _register(authz, admin)
    _register(authz, user)
    created = await make_kb(admin, name="受控库")

    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(user, created.kb_id, name="改名")
    assert exc.value.code == "FORBIDDEN"


async def test_update_of_another_workspaces_kb_is_forbidden(service, authz, make_kb) -> None:
    """别的租户的库对本租户而言是越权：403，不泄露它属于谁。"""
    owner = make_ctx()
    outsider = make_ctx()
    _register(authz, owner)
    _register(authz, outsider)
    created = await make_kb(owner, name="私有库")

    with pytest.raises(DomainError) as exc:
        await service.update_knowledge_base(outsider, created.kb_id, name="改名")
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_description_optional(service, authz) -> None:
    ctx = make_ctx()
    _register(authz, ctx)
    view = await service.create_knowledge_base(ctx, name="无描述")
    assert view.description is None
