"""越权回归专项 AUTH-01~12（端口 / Fake 层）。

对照《第一阶段功能实现需求》§5.1 与分工安排 §2.4 的越权用例清单，逐条编号验证。
权限模型是「管理员 / 用户」两角色 + 文档归属：一个账号只属一个工作区，
库级授权表已下线，用户可读可写，建库 / 改库 / 删库 / 代次运维仅管理员。

本套件覆盖授权判定层（真实 AuthzAdapter）与检索 / 引用的 Fake 层；
HTTP API 层见 test_authz_http.py。

运行：uv run pytest integration-tests/scenarios/s09_authz_regression -q
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from pyknora.contracts.enums import ActorType, GrantLevel, Role
from pyknora.contracts.errors import DomainError
from pyknora.contracts.identity import AuthContext, AuthPrincipal, RolePatch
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
                # 令牌摘要在全表唯一，每个会话各不相同。
                token_hash=session_id.hex * 2,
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


def _admin_a(seed) -> AuthContext:
    return _ctx(seed.admin_a, seed.ws_a, Role.WORKSPACE_ADMIN)


def _user_a(seed, user_id: uuid.UUID | None = None) -> AuthContext:
    return _ctx(user_id or seed.bob, seed.ws_a, Role.USER)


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
    """AUTH-01：无有效会话访问受保护资源 → 拒绝（HTTP 层 401 见 test_authz_http）。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.resolve(
            AuthPrincipal(user_id=s.admin_a, auth_session_id=uuid.uuid4()), s.ws_a, uuid.uuid4()
        )
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_auth02_role_is_server_derived(session_factory, authz, seed) -> None:
    """AUTH-02（零信任）：角色由服务端按成员关系派生，客户端无法注入。

    resolve() 只依据会话 + DB 成员关系生成 AuthContext.role；伪造 body/header 的
    role 不进入该路径。HTTP 层伪造 role=admin 的端到端验证见 test_authz_http。
    """
    s = await seed()
    bob_session = await _add_session(session_factory, s.bob)
    admin_session = await _add_session(session_factory, s.admin_a)
    bob = await authz.resolve(
        AuthPrincipal(user_id=s.bob, auth_session_id=bob_session), s.ws_a, uuid.uuid4()
    )
    admin = await authz.resolve(
        AuthPrincipal(user_id=s.admin_a, auth_session_id=admin_session), s.ws_a, uuid.uuid4()
    )
    assert bob.role == Role.USER
    assert admin.role == Role.WORKSPACE_ADMIN


# ── AUTH-03 / 04 / 05：跨工作区 列表 / 查看 / 修改 全拒 ──────────────────


async def test_auth03_cross_workspace_list_denied(authz, seed) -> None:
    """AUTH-03：A 工作区之外的人列不出 A 的库（伪造 A 的上下文 → 403）。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(
            _ctx(s.admin_b, s.ws_a, Role.WORKSPACE_ADMIN), [s.kb_a], GrantLevel.READ
        )
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_auth04_non_member_view_denied(authz, seed) -> None:
    """AUTH-04：非成员查看库/文档 → 拒绝，不泄露存在性。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(_ctx(s.outsider, s.ws_a, Role.USER), [s.kb_a], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN" and exc.value.status == 403


async def test_auth05_cross_workspace_modify_denied(authz, seed) -> None:
    """AUTH-05：跨工作区修改（WRITE / MANAGE）→ 403；不存在的库才是 404。"""
    s = await seed()
    for action in (GrantLevel.WRITE, GrantLevel.MANAGE):
        with pytest.raises(DomainError) as exc:
            await authz.require_kbs(_ctx(s.admin_b, s.ws_a, Role.WORKSPACE_ADMIN), [s.kb_a], action)
        assert exc.value.code == "FORBIDDEN" and exc.value.status == 403
    # 反过来：A 的管理员在自己的上下文里引用 B 的库 → 403（跨工作区），而不是 404。
    with pytest.raises(DomainError) as exc_foreign:
        await authz.require_kbs(_admin_a(s), [s.kb_b], GrantLevel.WRITE)
    assert exc_foreign.value.code == "FORBIDDEN" and exc_foreign.value.status == 403
    # 同工作区内不存在的库才是 404。
    with pytest.raises(DomainError) as exc_missing:
        await authz.require_kbs(_admin_a(s), [uuid.uuid4()], GrantLevel.WRITE)
    assert exc_missing.value.code == "NOT_FOUND" and exc_missing.value.status == 404


# ── AUTH-06 / 07：跨工作区 检索 / 引用 全拒（Fake 层）────────────────────


async def test_auth06_retrieval_scope_excludes_other_workspace(fake_env) -> None:
    """AUTH-06：检索前置按授权范围过滤，结果不含其他工作区/库的切片。"""
    env = fake_env
    _seed_chunk(env, env.ws_a, env.kb_a, "一线城市住宿费上限 500 元", "住宿费")
    _seed_chunk(env, env.ws_b, env.kb_b, "财务部报销流程说明", "财务")
    # 其他工作区的条目确实存在于索引中，但不属于本用户授权范围
    assert len(env.store.list_entries(workspace_id=env.ws_b)) == 1

    ctx_a = await env.authz.resolve(
        AuthPrincipal(user_id=env.bob, auth_session_id=uuid.uuid4()), env.ws_a, uuid.uuid4()
    )
    scope = await env.authz.require_kbs(ctx_a, [env.kb_a], GrantLevel.READ)
    active = await env.reader.active_scope(scope)
    hits = await env.retrieval.hybrid_search(active, "住宿费 500", _budget())

    assert hits, "应命中本工作区授权切片"
    assert all(h.ref.workspace_id == env.ws_a and h.ref.kb_id == env.kb_a for h in hits)


async def test_auth07_cross_workspace_excerpt_denied(fake_env) -> None:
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


# ── AUTH-08 / 09：用户角色的写权限边界 ───────────────────────────────────


async def test_auth08_user_can_read_and_write(authz, seed) -> None:
    """AUTH-08：普通用户可读、可上传（WRITE），不需要任何库级授权。"""
    s = await seed()
    bob = _user_a(s)
    for action in (GrantLevel.READ, GrantLevel.WRITE):
        scope = await authz.require_kbs(bob, [s.kb_a], action)
        assert scope.kb_ids == [s.kb_a] and scope.context.role == Role.USER


async def test_auth09_user_cannot_manage_knowledge_base(authz, seed) -> None:
    """AUTH-09：用户可写但不可删库（MANAGE 限管理员），也不可建库。"""
    s = await seed()
    bob = _user_a(s)
    await authz.require_kbs(bob, [s.kb_a], GrantLevel.WRITE)  # 写通过
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(bob, [s.kb_a], GrantLevel.MANAGE)  # 删库拒绝
    assert exc.value.code == "FORBIDDEN"
    with pytest.raises(DomainError) as exc_create:
        await authz.require_can_create_knowledge_base(bob)
    assert exc_create.value.code == "FORBIDDEN"


# ── AUTH-10 / 11：停用 / 删除后旧引用全拒 ───────────────────────────────


async def test_auth10_disabling_a_member_takes_effect_immediately(authz, tenancy, seed) -> None:
    """AUTH-10：停用即时生效——管理员移除成员后原访问立即被拒。"""
    s = await seed()
    bob = _user_a(s)
    await authz.require_kbs(bob, [s.kb_a], GrantLevel.WRITE)

    await tenancy.remove_member(_admin_a(s), s.bob)
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(bob, [s.kb_a], GrantLevel.READ)
    assert exc.value.code == "FORBIDDEN"
    # 后台复验同样拒绝：停用前接到的任务不能再读这个库。
    with pytest.raises(DomainError) as exc_recheck:
        await authz.recheck_actor(s.ws_a, s.bob, [s.kb_a], GrantLevel.READ)
    assert exc_recheck.value.code == "FORBIDDEN"


async def test_auth11_deleted_version_excerpt_denied(fake_env) -> None:
    """AUTH-11：文档删除/失效后，旧引用读原文 → 410 VERSION_UNAVAILABLE。"""
    env = fake_env
    ctx_b = await env.authz.resolve(
        AuthPrincipal(user_id=env.eve, auth_session_id=uuid.uuid4()), env.ws_b, uuid.uuid4()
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


async def test_auth12_rollback_does_not_expose_deleted_or_disabled(fake_env) -> None:
    """AUTH-12：回滚旧代次后，检索/引用仍受当前删除状态与权限约束。

    即使索引回滚至旧代次 G1（旧索引条目仍保留在 G1 中），
    1) 已删除文档因不在当前 active_scope 内，检索不返回且引用读原文返回 410 VERSION_UNAVAILABLE；
    2) 已停用成员在权限前置过滤与引用二次鉴权时均被实时拒绝（403 FORBIDDEN）。
    """
    env = fake_env
    bob = await env.authz.resolve(
        AuthPrincipal(user_id=env.bob, auth_session_id=uuid.uuid4()), env.ws_a, uuid.uuid4()
    )
    ref = _seed_chunk(env, env.ws_a, env.kb_a, "差旅住宿上限 600 元", "差旅")

    # 1. 删除文档后，即使旧代次 G1 的 chunk 仍在存储中，active_scope 已排除该版本，引用必拒 410
    env.reader.deactivate_document(env.ws_a, env.kb_a, ref.document_id)
    scope = await env.authz.require_kbs(bob, [env.kb_a], GrantLevel.READ)
    active = await env.reader.active_scope(scope, tx=None)
    assert ref.version_id not in active.active_version_ids
    with pytest.raises(DomainError) as exc_del:
        await env.reader.get_excerpt(bob, ref)
    assert exc_del.value.code == "VERSION_UNAVAILABLE"

    # 2. 重新激活版本后停用成员，即使旧代次 G1 仍在，权限前置过滤与引用二次鉴权均必拒 403
    env.reader.register_active_version(env.ws_a, env.kb_a, ref.document_id, ref.version_id)
    env.authz.set_member_enabled(env.ws_a, env.bob, enabled=False)
    with pytest.raises(DomainError) as exc_rev_search:
        await env.authz.require_kbs(bob, [env.kb_a], GrantLevel.READ)
    assert exc_rev_search.value.code == "FORBIDDEN"
    with pytest.raises(DomainError) as exc_rev_excerpt:
        await env.reader.get_excerpt(bob, ref)
    assert exc_rev_excerpt.value.code == "FORBIDDEN"


# ── 补充：请求上下文不可伪造 ────────────────────────────────────────────


async def test_forged_admin_role_in_context_is_ignored(authz, seed) -> None:
    """用户在上下文里自称管理员：角色按库里的成员记录重判，MANAGE 依然 403。"""
    s = await seed()
    forged = _ctx(s.bob, s.ws_a, Role.WORKSPACE_ADMIN)
    scope = await authz.require_kbs(forged, [s.kb_a], GrantLevel.WRITE)
    assert scope.context.role == Role.USER
    with pytest.raises(DomainError) as exc:
        await authz.require_kbs(forged, [s.kb_a], GrantLevel.MANAGE)
    assert exc.value.code == "FORBIDDEN"


async def test_last_admin_cannot_be_removed(authz, tenancy, seed) -> None:
    """每个工作区至少保留一位启用的管理员：移除最后一位 → 409。"""
    s = await seed()
    with pytest.raises(DomainError) as exc:
        await tenancy.remove_member(_admin_a(s), s.admin_a)
    assert exc.value.code == "INVALID_STATE" and exc.value.status == 409
    await authz.require_kbs(_admin_a(s), [s.kb_a], GrantLevel.MANAGE)


async def test_admin_can_hand_over_the_role(tenancy, authz, seed) -> None:
    """管理员可以把用户提升为管理员，再把自己降为用户；工作区始终留有管理员。"""
    s = await seed()
    admin_ctx = _admin_a(s)
    promoted = await tenancy.patch_member(admin_ctx, s.bob, RolePatch(role=Role.WORKSPACE_ADMIN))
    assert promoted.role == Role.WORKSPACE_ADMIN
    demoted = await tenancy.patch_member(admin_ctx, s.admin_a, RolePatch(role=Role.USER))
    assert demoted.role == Role.USER
    await authz.require_kbs(_ctx(s.bob, s.ws_a, Role.WORKSPACE_ADMIN), [s.kb_a], GrantLevel.MANAGE)
