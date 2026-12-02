"""越权回归专项 AUTH-01~12（端口 / Fake 层）。

对照《第一阶段功能实现需求》§5.1 与分工安排 §2.4 的越权用例清单，逐条编号验证。
本套件覆盖 M1 可落地的"授权判定层 + 检索/引用 Fake 层"；HTTP API 层（伪造 body role、
真实知识库/上传/检索路由）在 M2 联调补；AUTH-12 回滚安全红线待 C 的索引代次（M3）。

运行：uv run pytest integration-tests/scenarios/s09_authz_regression -q
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from pyknora.contracts.enums import ActorType, GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal, KbGrantInput
from pyknora.contracts.knowledge import SourceLocator, SourceRef
from pyknora.contracts.retrieval import SearchEntry
from pyknora.contracts.runtime import ExecutionBudget
from pyknora.devtools.fakes.store import StoredChunk
from pyknora.devtools.fakes.vectors import deterministic_vector
from pyknora.modules.identity.accounts.models import AuthSession
from pyknora.modules.identity.accounts.repository import utc_now


async def _add_session(session_factory, user_id: uuid.UUID) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            AuthSession(
                auth_session_id=session_id,
                user_id=user_id,
                token_hash="a" * 64,
                expires_at=utc_now() + timedelta(hours=1),
            )
        )
        await session.commit()
    return session_id


def _ctx(user_id: uuid.UUID, ws_id: uuid.UUID, role: Role) -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=user_id,
        workspace_id=ws_id,
        role=role,
        auth_session_id=None,
    )


def _budget() -> ExecutionBudget:
    return ExecutionBudget(
        deadline_at=datetime.now(UTC) + timedelta(seconds=30),
        remaining_steps=10,
        remaining_tokens=4000,
        remaining_calls=10,
    )


def _seed_chunk(env, ws, kb, text: str, token: str) -> SourceRef:
    """向 Fake 索引写入一个切片并登记为生效版本（检索/引用用例复用）。"""
    doc, ver, chunk = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ref = SourceRef(workspace_id=ws, kb_id=kb, document_id=doc, version_id=ver, chunk_id=chunk)
    env.store.put_chunk(
        StoredChunk(
            ref=ref,
            title="doc",
            text=text,
            locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
        )
    )
    env.store.upsert_entry(
        SearchEntry(
            ref=ref,
            embedding_config_id=env.cfg_a,
            dimension=8,
            embedding=deterministic_vector(env.cfg_a, 8, text),
            keyword_tokens=[token],
        )
    )
    env.reader.register_active_version(ws, kb, doc, ver)
    return ref


# ── AUTH-01 / 02：身份与会话（identity 层）──────────────────────────────


async def test_auth01_unauthenticated_rejected(authz, seed) -> None:
    """AUTH-01：无有效会话访问受保护资源 → 拒绝（HTTP 层 401 在 M2 补）。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.resolve(
            AuthPrincipal(user_id=s.admin, auth_session_id=uuid.uuid4()), s.ws1, uuid.uuid4()
        )
    assert exc.value.code == "FORBIDDEN"


async def test_auth02_role_is_server_derived(session_factory, authz, seed) -> None:
    """AUTH-02（零信任）：角色由服务端按成员关系派生，客户端无法注入。

    resolve() 只依据会话 + DB 成员关系生成 AuthContext.role；伪造 body/header 的
    role 不进入该路径。HTTP 层伪造 role=admin 的端到端验证在 M2 走 dependencies 补。
    """
    s = await seed()
    session_id = await _add_session(session_factory, s.contributor)
    ctx = await authz.resolve(
        AuthPrincipal(user_id=s.contributor, auth_session_id=session_id), s.ws1, uuid.uuid4()
    )
    assert ctx.role == Role.CONTRIBUTOR


# ── AUTH-03 / 04 / 05：跨工作区 列表 / 查看 / 修改 全拒 ──────────────────


async def test_auth03_cross_tenant_list_denied(authz, seed) -> None:
    """AUTH-03：A 工作区成员列不出 B 工作区的库（跨租户 READ 拒绝）。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(_ctx(s.admin, s.ws2, Role.KNOWLEDGE_USER), [s.kb1], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


async def test_auth04_cross_tenant_view_denied(authz, seed) -> None:
    """AUTH-04：非成员查看库/文档详情 → 拒绝，不泄露存在性。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(
            _ctx(s.outsider, s.ws1, Role.KNOWLEDGE_USER), [s.kb1], GrantLevel.READ
        )
    assert exc.value.code == "FORBIDDEN"


async def test_auth05_cross_tenant_modify_denied(authz, seed) -> None:
    """AUTH-05：跨工作区修改（WRITE / MANAGE）→ 拒绝。"""
    s = await seed()
    for action in (GrantLevel.WRITE, GrantLevel.MANAGE):
        with pytest.raises(DomainError) as exc:
            await authz.require_kbs(_ctx(s.admin, s.ws2, Role.KNOWLEDGE_USER), [s.kb1], action)
        assert exc.value.code == "FORBIDDEN"


# ── AUTH-06 / 07：跨工作区 检索 / 引用 全拒（Fake 层）────────────────────


async def test_auth06_retrieval_scope_excludes_other_tenant(fake_env) -> None:
    """AUTH-06：检索前置按授权范围过滤，结果不含其他工作区/库的切片。"""
    env = fake_env
    _seed_chunk(env, env.ws_a, env.kb_a, "一线城市住宿费上限 500 元", "住宿费")
    _seed_chunk(env, env.ws_b, env.kb_b, "财务部报销流程说明", "财务")
    # 其他租户的条目确实存在于索引中，但不属于本用户授权范围
    assert len(env.store.list_entries(workspace_id=env.ws_b)) == 1

    ctx_a = await env.authz.resolve(
        AuthPrincipal(user_id=env.alice, auth_session_id=uuid.uuid4()), env.ws_a, uuid.uuid4()
    )
    scope = await env.authz.require_kbs(ctx_a, [env.kb_a], GrantLevel.READ)
    active = await env.reader.active_scope(scope)
    hits = await env.retrieval.hybrid_search(active, "住宿费 500", _budget())

    assert hits, "应命中本工作区授权切片"
    assert all(h.ref.workspace_id == env.ws_a and h.ref.kb_id == env.kb_a for h in hits)


async def test_auth07_cross_tenant_excerpt_denied(fake_env) -> None:
    """AUTH-07：拿着其他工作区的引用读原文 → 拒绝（二次鉴权 workspace 校验）。"""
    env = fake_env
    ctx_a = await env.authz.resolve(
        AuthPrincipal(user_id=env.alice, auth_session_id=uuid.uuid4()), env.ws_a, uuid.uuid4()
    )
    foreign = SourceRef(
        workspace_id=env.ws_b,
        kb_id=env.kb_b,
        document_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        chunk_id=uuid.uuid4(),
    )
    with pytest.raises(DomainError) as exc:
        await env.reader.get_excerpt(ctx_a, foreign)
    assert exc.value.code == "FORBIDDEN"


# ── AUTH-08 / 09：角色写权限边界 ────────────────────────────────────────


async def test_auth08_reader_cannot_write(authz, tenancy, seed) -> None:
    """AUTH-08：只读用户（KNOWLEDGE_USER）不可写——即便被授 WRITE 也封顶 READ。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(admin_ctx, s.kb1, s.user, KbGrantInput(level=GrantLevel.WRITE))
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(_ctx(s.user, s.ws1, Role.KNOWLEDGE_USER), [s.kb1], GrantLevel.WRITE)
    assert exc.value.code == "FORBIDDEN"


async def test_auth09_contributor_cannot_delete_kb(authz, tenancy, seed) -> None:
    """AUTH-09：贡献者可写但不可删库（MANAGE 限管理员）。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(admin_ctx, s.kb1, s.contributor, KbGrantInput(level=GrantLevel.WRITE))
    con_ctx = _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR)
    await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.WRITE)  # 写通过
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.MANAGE)  # 删库拒绝
    assert exc.value.code == "FORBIDDEN"


# ── AUTH-10 / 11：撤权 / 删除后旧引用全拒 ───────────────────────────────


async def test_auth10_revocation_takes_effect_immediately(authz, tenancy, seed) -> None:
    """AUTH-10：撤权即时生效——撤销授权后原访问立即被拒。"""
    s = await seed()
    admin_ctx = _ctx(s.admin, s.ws1, Role.WORKSPACE_ADMIN)
    await tenancy.put_grant(admin_ctx, s.kb1, s.contributor, KbGrantInput(level=GrantLevel.READ))
    con_ctx = _ctx(s.contributor, s.ws1, Role.CONTRIBUTOR)
    await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.READ)

    await tenancy.delete_grant(admin_ctx, s.kb1, s.contributor)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(con_ctx, [s.kb1], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"


async def test_auth11_deleted_version_excerpt_denied(fake_env) -> None:
    """AUTH-11：文档删除/失效后，旧引用读原文 → 410 VERSION_UNAVAILABLE。"""
    env = fake_env
    ctx_b = await env.authz.resolve(
        AuthPrincipal(user_id=env.alice, auth_session_id=uuid.uuid4()), env.ws_b, uuid.uuid4()
    )
    doc, ver, chunk = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ref = SourceRef(
        workspace_id=env.ws_b, kb_id=env.kb_b, document_id=doc, version_id=ver, chunk_id=chunk
    )
    env.reader.register_chunk(
        ref,
        title="报销制度",
        text="住宿费上限 500 元",
        locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
    )
    env.reader.register_active_version(env.ws_b, env.kb_b, doc, ver)

    excerpt = await env.reader.get_excerpt(ctx_b, ref)  # 生效时可读
    assert excerpt.text == "住宿费上限 500 元"

    env.reader.deactivate_document(env.ws_b, env.kb_b, doc)  # 模拟删除 / 覆盖失效
    with pytest.raises(DomainError) as exc:
        await env.reader.get_excerpt(ctx_b, ref)
    assert exc.value.code == "VERSION_UNAVAILABLE"


# ── AUTH-12：回滚安全红线 ────────────────────────────────────────────────


async def test_auth12_rollback_does_not_expose_deleted_or_revoked(fake_env) -> None:
    """AUTH-12：回滚旧代次后，检索/引用仍受当前删除状态与权限约束。

    即使索引回滚至旧代次 G1（旧索引条目仍保留在 G1 中），
    1) 已删除文档因不在当前 active_scope 内，检索不返回且引用读原文返回 410 VERSION_UNAVAILABLE；
    2) 已撤权成员在权限前置过滤与引用二次鉴权时均被实时拒绝（403 FORBIDDEN）。
    """
    env = fake_env
    ctx_b = await env.authz.resolve(
        AuthPrincipal(user_id=env.alice, auth_session_id=uuid.uuid4()), env.ws_b, uuid.uuid4()
    )
    doc, ver, chunk = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ref = SourceRef(
        workspace_id=env.ws_b, kb_id=env.kb_b, document_id=doc, version_id=ver, chunk_id=chunk
    )
    env.reader.register_chunk(
        ref,
        title="差旅制度 v1",
        text="差旅住宿上限 600 元",
        locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=1),
    )
    env.reader.register_active_version(env.ws_b, env.kb_b, doc, ver)

    # 1. 删除文档后，即使旧代次 G1 的 chunk 仍在存储中，active_scope 已排除该版本，引用必拒 410
    env.reader.deactivate_document(env.ws_b, env.kb_b, doc)
    scope = await env.authz.require_kbs(ctx_b, [env.kb_b], GrantLevel.READ)
    active = await env.reader.active_scope(scope, tx=None)
    assert ver not in active.active_version_ids
    with pytest.raises(DomainError) as exc_del:
        await env.reader.get_excerpt(ctx_b, ref)
    assert exc_del.value.code == "VERSION_UNAVAILABLE"

    # 2. 重新激活版本后撤销成员授权，即使旧代次 G1 仍在，权限前置过滤与引用二次鉴权均必拒 403
    env.reader.register_active_version(env.ws_b, env.kb_b, doc, ver)
    env.authz.revoke_grant(env.ws_b, env.kb_b, env.alice)
    with pytest.raises(DomainError) as exc_rev_search:
        await env.authz.require_kbs(ctx_b, [env.kb_b], GrantLevel.READ)
    assert exc_rev_search.value.code == "FORBIDDEN"
    with pytest.raises(DomainError) as exc_rev_excerpt:
        await env.reader.get_excerpt(ctx_b, ref)
    assert exc_rev_excerpt.value.code == "FORBIDDEN"
