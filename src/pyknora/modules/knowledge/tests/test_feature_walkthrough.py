"""B 模块功能测试：用「报销制度说明」真实数据跑通知识库 CRUD 全流程。

本文件是【功能验证脚本】（非单测断言，而是逐步演示各功能步骤能否跑通），
每个步骤打印实际结果与异常点，便于人工核对。数据源：
``tests/data/报销制度说明（测试数据）.txt``。

步骤：
  1. 创建知识库（名称=报销制度，描述=文档摘要）
  2. 查询单个知识库
  3. 更新知识库（改描述）
  4. 列表知识库（工作区隔离）
  5. 同名冲突（409）
  6. 越权/不存在（404）

依赖：SQLite 内存库 + FakeAuthzPort（符合 AuthzPort 契约，内存实现）。
"""

from __future__ import annotations

import uuid
from pathlib import Path

from pyknora.contracts.enums import Role
from pyknora.contracts.errors import DomainError
from pyknora.shared.db.metadata import import_module_tables

from .conftest import make_ctx

DATA_FILE = Path(__file__).parent / "data" / "报销制度说明（测试数据）.txt"


def _load_doc() -> str:
    """读取报销制度测试数据全文。"""
    return DATA_FILE.read_text(encoding="utf-8")


async def test_feature_walkthrough_knowledge_crud(session_factory, authz, service) -> None:
    """逐步跑通知识库 CRUD，打印每步结果。"""
    import_module_tables()
    print("\n================= B 模块功能测试：报销制度知识库 CRUD =================")

    # ── 准备数据 ──
    full_text = _load_doc()
    title = "报销制度说明"
    summary = full_text.split("\n", 1)[0]  # 首行作为描述摘要
    print(f"\n[数据] 已加载测试数据：{DATA_FILE.name}（{len(full_text)} 字符）")
    print(f"[数据] 标题：{title}；描述摘要：{summary}")

    ws_id = uuid.uuid4()
    ctx = make_ctx(workspace_id=ws_id, role=Role.WORKSPACE_ADMIN)
    # 注册管理员成员；库建好后登记到 FakeAuthzPort（真实装配里由数据库承担）。
    authz.set_member(ws_id, ctx.actor_id, Role.WORKSPACE_ADMIN)

    # ── 步骤 1：创建知识库 ──
    print("\n── 步骤 1：创建知识库 ──")
    view = await service.create_knowledge_base(
        ctx, name=title, description="费用报销管理制度（简易版）"
    )
    print(f"  ✅ 创建成功：kb_id={view.kb_id}")
    print(f"     name={view.name!r}, workspace_id={view.workspace_id}")
    print(f"     description={view.description!r}")
    print(f"     created_at={view.created_at}")
    kb_id = view.kb_id
    authz.register_kb(ws_id, kb_id)

    # ── 步骤 2：查询单个知识库 ──
    print("\n── 步骤 2：查询单个知识库 ──")
    got = await service.get_knowledge_base(ctx, kb_id)
    assert got.kb_id == kb_id
    assert got.name == title
    print(f"  ✅ 查询成功：{got.name!r} / {got.description!r}")

    # ── 步骤 3：更新知识库描述 ──
    print("\n── 步骤 3：更新知识库 ──")
    updated = await service.update_knowledge_base(
        ctx, kb_id, description="费用报销管理制度（简易版）· 已更新"
    )
    assert updated.description == "费用报销管理制度（简易版）· 已更新"
    print(f"  ✅ 更新成功：description={updated.description!r}")

    # ── 步骤 4：列表知识库（工作区隔离） ──
    print("\n── 步骤 4：列表知识库 ──")
    items = await service.list_knowledge_bases(ctx)
    names = [item.name for item in items]
    assert title in names
    print(f"  ✅ 列表成功：本工作区共 {len(items)} 个知识库 → {names}")

    # 另一个工作区不应看到本库
    other_ctx = make_ctx(workspace_id=uuid.uuid4())
    other_items = await service.list_knowledge_bases(other_ctx)
    assert all(item.name != title for item in other_items)
    print(f"  ✅ 工作区隔离：另一工作区列表为空/不含本库（{len(other_items)} 个）")

    # ── 步骤 5：同名冲突（409） ──
    print("\n── 步骤 5：同名冲突（预期 409） ──")
    try:
        await service.create_knowledge_base(ctx, name=title)
        print("  ❌ 异常点：未抛出同名冲突！")
        raise AssertionError("同名知识库不应创建成功")
    except DomainError as exc:
        assert exc.code == "KB_NAME_CONFLICT"
        print(f"  ✅ 正确拦截：code={exc.code}（{exc.message}）")

    # ── 步骤 6：越权/不存在 ──
    print("\n── 步骤 6：跨工作区查询（预期 403）──")
    authz.set_member(other_ctx.workspace_id, other_ctx.actor_id, Role.WORKSPACE_ADMIN)
    try:
        await service.get_knowledge_base(other_ctx, kb_id)
        print("  ❌ 异常点：跨工作区查询未拦截！")
        raise AssertionError("跨工作区不应返回结果")
    except DomainError as exc:
        assert exc.code == "FORBIDDEN"
        print(f"  ✅ 正确拦截：code={exc.code}（跨工作区越权，不泄露内容）")

    print("\n================= 功能测试全部步骤跑通 ✅ =================")


async def test_document_text_integrity(session_factory) -> None:
    """验证报销制度测试数据可被完整读取（为后续文档导入功能做准备）。"""
    full_text = _load_doc()
    # 完整性检查：应包含章节标题
    for keyword in ("第一章", "第二章", "报销凭证", "差旅费标准", "审批权限", "第七章"):
        assert keyword in full_text, f"测试数据缺失关键章节：{keyword}"
    print(f"\n[数据完整性] 报销制度文本共 {len(full_text)} 字符，章节完整 ✅")
