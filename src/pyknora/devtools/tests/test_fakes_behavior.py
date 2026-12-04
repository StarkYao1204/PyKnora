"""Behavioral and fault-injection tests for the 7 deterministic port fakes."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from pyknora.devtools.compat.clock import FakeClock
from pyknora.devtools.compat.dtos import (
    AttemptRef,
    AuditEventInput,
    AuthPrincipal,
    EmbeddingMigrationPlan,
    ExecutionBudget,
    ModelRuntime,
    RunOutcome,
    RunStartSpec,
    SearchEntry,
    SourceLocator,
    SourceRef,
    VersionRef,
)
from pyknora.devtools.compat.enums import (
    AuditOutcome,
    GrantLevel,
    ModelConfigStatus,
    ModelType,
    Role,
    RunKind,
    RunStatus,
)
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes import (
    FakeAuthzPort,
    FakeContentReader,
    FakeIndexWritePort,
    FakeModelConfigPort,
    FakeModelProviderPort,
    FakeRetrievalPort,
    FakeRunPort,
    FaultInjector,
    FaultRule,
    InMemoryIndexStore,
    vector_sample_sha256,
)
from pyknora.devtools.seeds import load_tenant_seed_dataset, seed_into_fake_authz


@pytest.mark.asyncio
async def test_authz_single_membership_roles_and_immediate_disable() -> None:
    dataset = load_tenant_seed_dataset()
    authz = FakeAuthzPort()
    seed_into_fake_authz(dataset, authz)

    ws_a = dataset.workspace_by_key("workspace_a").workspace_id
    ws_b = dataset.workspace_by_key("workspace_b").workspace_id
    kb_a = dataset.kb_by_key("kb_a_policies").kb_id
    kb_b = dataset.kb_by_key("kb_b_policies").kb_id
    alice = dataset.user_by_key("alice_admin_a").user_id
    carol = dataset.user_by_key("carol_user_a").user_id

    # One account belongs to exactly one workspace: Alice administers A, is nobody in B.
    alice_principal = AuthPrincipal(user_id=alice, auth_session_id=uuid4())
    ctx_a = await authz.resolve(alice_principal, ws_a, uuid4())
    assert ctx_a.role == Role.WORKSPACE_ADMIN
    with pytest.raises(DomainError) as foreign_err:
        await authz.resolve(alice_principal, ws_b, uuid4())
    assert foreign_err.value.code == "FORBIDDEN" and foreign_err.value.status == 403

    # Admin holds MANAGE; a user holds READ and WRITE but never MANAGE.
    carol_ctx = await authz.resolve(
        AuthPrincipal(user_id=carol, auth_session_id=uuid4()), ws_a, uuid4()
    )
    assert carol_ctx.role == Role.USER
    for action in (GrantLevel.READ, GrantLevel.WRITE):
        assert (await authz.require_kbs(carol_ctx, [kb_a], action)).kb_ids == [kb_a]
    with pytest.raises(DomainError) as manage_err:
        await authz.require_kbs(carol_ctx, [kb_a], GrantLevel.MANAGE)
    assert manage_err.value.code == "FORBIDDEN" and manage_err.value.status == 403
    await authz.require_can_create_knowledge_base(ctx_a)
    with pytest.raises(DomainError) as create_err:
        await authz.require_can_create_knowledge_base(carol_ctx)
    assert create_err.value.code == "FORBIDDEN"

    # Another workspace's knowledge base is forbidden (403); an unknown one reads as missing (404).
    with pytest.raises(DomainError) as exc_info:
        await authz.require_kbs(ctx_a, [kb_a, kb_b], GrantLevel.READ)
    assert exc_info.value.code == "FORBIDDEN"
    assert exc_info.value.status == 403
    with pytest.raises(DomainError) as unknown_err:
        await authz.require_kbs(ctx_a, [uuid4()], GrantLevel.READ)
    assert unknown_err.value.code == "NOT_FOUND"
    assert unknown_err.value.status == 404
    authz.unregister_kb(kb_a)
    with pytest.raises(DomainError) as deleted_err:
        await authz.require_kbs(ctx_a, [kb_a], GrantLevel.READ)
    assert deleted_err.value.code == "NOT_FOUND"
    authz.register_kb(ws_a, kb_a)

    # Disabling Carol takes effect immediately on recheck_actor.
    scope = await authz.recheck_actor(ws_a, carol, [kb_a], GrantLevel.WRITE)
    assert scope.kb_ids == [kb_a]
    authz.set_member_enabled(ws_a, carol, enabled=False)
    with pytest.raises(DomainError) as disabled_err:
        await authz.recheck_actor(ws_a, carol, [kb_a], GrantLevel.WRITE)
    assert disabled_err.value.code == "FORBIDDEN"


@pytest.mark.asyncio
async def test_run_port_single_terminal_status_and_audit() -> None:
    clock = FakeClock()
    runs = FakeRunPort(clock=clock)
    dataset = load_tenant_seed_dataset()
    authz = FakeAuthzPort()
    seed_into_fake_authz(dataset, authz)
    ws_a = dataset.workspace_by_key("workspace_a").workspace_id
    alice = dataset.user_by_key("alice_admin_a").user_id
    ctx = await authz.resolve(AuthPrincipal(user_id=alice, auth_session_id=uuid4()), ws_a, uuid4())

    run = await runs.start(RunStartSpec(context=ctx, kind=RunKind.INGEST))
    assert run.status == RunStatus.RUNNING
    clock.advance(timedelta(seconds=5))

    finished = await runs.finish(ctx, run.run_id, RunOutcome(status=RunStatus.COMPLETED))
    assert finished.status == RunStatus.COMPLETED
    first_finished_at = finished.finished_at

    # Second concurrent terminal attempt must keep original terminal state.
    clock.advance(timedelta(seconds=10))
    second = await runs.finish(ctx, run.run_id, RunOutcome(status=RunStatus.CANCELLED))
    assert second.status == RunStatus.COMPLETED
    assert second.finished_at == first_finished_at

    await runs.audit(
        AuditEventInput(
            context=ctx,
            action="kb.read",
            outcome=AuditOutcome.DENIED,
            target_type="knowledge_base",
            reason_code="FORBIDDEN",
        )
    )
    assert len(runs.list_audits(ws_a)) == 1


@pytest.mark.asyncio
async def test_index_write_embedding_retrieval_and_migration_isolation() -> None:
    clock = FakeClock()
    faults = FaultInjector()
    store = InMemoryIndexStore()
    authz = FakeAuthzPort()
    dataset = load_tenant_seed_dataset()
    seed_into_fake_authz(dataset, authz)

    ws_a = dataset.workspace_by_key("workspace_a").workspace_id
    kb_a = dataset.kb_by_key("kb_a_policies").kb_id
    bob = dataset.user_by_key("bob_user_a").user_id

    model_cfg = FakeModelConfigPort(fault_injector=faults)
    cfg_v1 = UUID("10000000-0000-4000-8000-000000000501")
    cfg_v2 = UUID("10000000-0000-4000-8000-000000000502")
    model_cfg.register_config(
        ModelRuntime(
            workspace_id=ws_a,
            model_config_id=cfg_v1,
            model_type=ModelType.EMBEDDING,
            config_version=1,
            provider="mock",
            endpoint="https://mock-embeddings/v1/embeddings",
            model_name="mock-embed-384",
            api_key=SecretStr("sk-test-v1"),
            timeout_ms=5000,
            embedding_dimension=8,
        ),
        status=ModelConfigStatus.ACTIVE,
    )
    model_cfg.register_config(
        ModelRuntime(
            workspace_id=ws_a,
            model_config_id=cfg_v2,
            model_type=ModelType.EMBEDDING,
            config_version=2,
            provider="mock",
            endpoint="https://mock-embeddings/v1/embeddings",
            model_name="mock-embed-512",
            api_key=SecretStr("sk-test-v2"),
            timeout_ms=5000,
            embedding_dimension=12,
        ),
        status=ModelConfigStatus.DRAFT,
    )

    provider = FakeModelProviderPort(model_cfg, clock=clock, fault_injector=faults)
    index_writer = FakeIndexWritePort(store=store, fault_injector=faults)
    reader = FakeContentReader(authz=authz, store=store, fault_injector=faults)
    retrieval = FakeRetrievalPort(store=store, model_config=model_cfg, fault_injector=faults)

    ctx = await authz.resolve(AuthPrincipal(user_id=bob, auth_session_id=uuid4()), ws_a, uuid4())
    budget = ExecutionBudget(
        deadline_at=clock.now() + timedelta(seconds=30),
        remaining_steps=10,
        remaining_tokens=4000,
        remaining_calls=10,
    )

    # Inject a fail-once rate limit fault to verify deterministic fault injection & retry.
    faults.add_rule(
        FaultRule(
            port="ModelProviderPort",
            method="embed_texts",
            error_code="RATE_LIMITED",
            on_call=1,
            remaining_hits=1,
            retryable=True,
        )
    )
    with pytest.raises(DomainError) as rl_err:
        await provider.embed_texts(ctx, ["住宿费上限 500 元"])
    assert rl_err.value.code == "RATE_LIMITED"
    assert rl_err.value.retryable is True

    # Retry succeeds deterministically.
    batch_1 = await provider.embed_texts(ctx, ["住宿费上限 500 元", "餐补 100 元"])
    batch_1_repeat = await provider.embed_texts(ctx, ["住宿费上限 500 元", "餐补 100 元"])
    assert batch_1.dimension == 8
    assert batch_1.vectors == batch_1_repeat.vectors

    # Write entries idempotently using AttemptRef.
    doc_id = uuid4()
    ver_id = uuid4()
    chunk_id = uuid4()
    attempt = AttemptRef(
        workspace_id=ws_a,
        job_id=uuid4(),
        attempt_id=uuid4(),
        attempt_no=1,
        target_id=ver_id,
    )
    ref = SourceRef(
        workspace_id=ws_a,
        kb_id=kb_a,
        document_id=doc_id,
        version_id=ver_id,
        chunk_id=chunk_id,
    )
    tx = object()
    generation_id = uuid4()
    entry = SearchEntry(
        ref=ref,
        embedding_config_id=cfg_v1,
        dimension=8,
        embedding=batch_1.vectors[0],
        keyword_tokens=["住宿费", "500"],
    )

    # Stale/unregistered attempt is rejected.
    with pytest.raises(DomainError) as stale_err:
        await index_writer.upsert_pending(attempt, generation_id, [entry], tx)
    assert stale_err.value.code == "INVALID_STATE"

    index_writer.set_valid_attempt(attempt)
    assert await index_writer.upsert_pending(attempt, generation_id, [entry], tx) == 1
    assert await index_writer.upsert_pending(attempt, generation_id, [entry], tx) == 1
    assert len(index_writer.query_entries(workspace_id=ws_a, version_id=ver_id)) == 1

    reader.register_chunk(
        ref,
        title="reimbursement_policy_v1.txt",
        text="一线城市住宿费上限 500 元",
        locator=SourceLocator(kind="TEXT_LINES", line_start=1, line_end=2),
    )
    reader.register_active_version(ws_a, kb_a, doc_id, ver_id)

    scope = await authz.require_kbs(ctx, [kb_a], GrantLevel.READ)
    active_scope = await reader.active_scope(scope, None)
    hits = await retrieval.hybrid_search(active_scope, "住宿费 500", budget)
    assert len(hits) == 1
    assert hits[0].ref.version_id == ver_id

    # Migration plan produces distinct vectors & hashes under cfg_v2 without mixing search.
    plan = EmbeddingMigrationPlan(
        plan_id=uuid4(),
        workspace_id=ws_a,
        from_config_id=cfg_v1,
        to_config_id=cfg_v2,
        active_version_snapshot_sha256="a" * 64,
        created_at=clock.now(),
    )
    model_cfg.register_migration_plan(plan)
    batch_2 = await provider.embed_texts(ctx, ["住宿费上限 500 元"], migration_plan=plan)
    assert batch_2.dimension == 12
    assert batch_2.model_config_id == cfg_v2
    assert vector_sample_sha256([batch_1.vectors[0]]) != vector_sample_sha256(batch_2.vectors)

    # Dimension mismatch fault rule triggers UPSTREAM_BAD_RESPONSE.
    faults.add_rule(
        FaultRule(
            port="ModelProviderPort",
            method="embed_texts",
            error_code="DIM_MISMATCH",
            remaining_hits=1,
            override_dimension=99,
        )
    )
    with pytest.raises(DomainError) as dim_err:
        await provider.embed_texts(ctx, ["test"])
    assert dim_err.value.code == "UPSTREAM_BAD_RESPONSE"

    # Deleting version removes index entries.
    deleted = await index_writer.delete_version(
        VersionRef(workspace_id=ws_a, kb_id=kb_a, document_id=doc_id, version_id=ver_id),
        tx,
    )
    assert deleted == 1
    assert index_writer.query_entries(workspace_id=ws_a, version_id=ver_id) == []
