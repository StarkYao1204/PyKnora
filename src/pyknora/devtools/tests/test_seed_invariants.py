"""Tests for dual-tenant seed invariants, idempotency, and document fixture hashes."""

from __future__ import annotations

import json
import subprocess
import sys
from uuid import uuid4

import pytest

from pyknora.devtools.fakes import FakeAuthzPort
from pyknora.devtools.seeds import (
    MAX_UPLOAD_BYTES,
    generate_oversized_bytes,
    load_document_fixtures,
    load_tenant_seed_dataset,
    seed_into_fake_authz,
    validate_tenant_seed_invariants,
    verify_document_fixture_hashes,
)


def test_tenant_seed_dataset_invariants_and_idempotency() -> None:
    dataset = load_tenant_seed_dataset()
    authz = FakeAuthzPort()
    first = seed_into_fake_authz(dataset, authz)
    second = seed_into_fake_authz(dataset, authz)
    assert first == second
    assert first.workspace_count == 2
    assert first.membership_count == len(dataset.memberships)
    assert first.disabled_membership_count >= 1
    assert "TestPassword" not in first.model_dump_json()


def test_tenant_seed_validator_rejects_user_in_two_workspaces() -> None:
    """一个账号只属一个工作区：同一 user_id 出现在两个工作区的成员表里即非法。"""
    dataset = load_tenant_seed_dataset()
    ws_a = dataset.workspace_by_key("workspace_a").workspace_id
    ws_b = dataset.workspace_by_key("workspace_b").workspace_id
    bob = dataset.user_by_key("bob_user_a").user_id
    extra = dataset.memberships[0].model_copy(update={"workspace_id": ws_b, "user_id": bob})
    broken = dataset.model_copy(update={"memberships": (*dataset.memberships, extra)})
    assert ws_a != ws_b
    with pytest.raises(ValueError, match="more than one workspace"):
        validate_tenant_seed_invariants(broken)


def test_tenant_seed_validator_rejects_workspace_without_enabled_admin() -> None:
    dataset = load_tenant_seed_dataset()
    demoted = dataset.memberships[0].model_copy(update={"role": "USER"})
    broken = dataset.model_copy(update={"memberships": (demoted, *dataset.memberships[1:])})
    with pytest.raises(ValueError, match="needs an enabled admin"):
        validate_tenant_seed_invariants(broken)


def test_tenant_seed_validator_rejects_missing_disabled_membership_sample() -> None:
    dataset = load_tenant_seed_dataset()
    enabled_all = tuple(m.model_copy(update={"enabled": True}) for m in dataset.memberships)
    broken = dataset.model_copy(update={"memberships": enabled_all})
    with pytest.raises(ValueError, match="disabled membership"):
        validate_tenant_seed_invariants(broken)


def test_tenant_seed_validator_rejects_kb_outside_seed_workspaces() -> None:
    dataset = load_tenant_seed_dataset()
    foreign_kb = dataset.initial_kbs[0].model_copy(update={"workspace_id": uuid4()})
    broken = dataset.model_copy(update={"initial_kbs": (foreign_kb, *dataset.initial_kbs[1:])})
    with pytest.raises(ValueError, match="unknown workspace_id"):
        validate_tenant_seed_invariants(broken)


def test_tenants_cli_memory_mode_runs_cleanly_without_secrets() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pyknora.devtools.seeds.tenants", "--mode", "memory"],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["mode"] == "memory"
    assert payload["workspace_count"] == 2
    assert "TestPassword" not in proc.stdout


def test_document_fixtures_manifest_hashes_match_files() -> None:
    fixtures = load_document_fixtures()
    assert "txt_reimbursement_v1" in fixtures
    assert "txt_reimbursement_v2" in fixtures
    assert "md_tech_manual_v1" in fixtures
    assert "txt_empty_boundary" in fixtures
    assert "txt_invalid_utf8" in fixtures
    assert verify_document_fixture_hashes(fixtures) == []


def test_generate_oversized_bytes_exceeds_30mb_limit() -> None:
    payload = generate_oversized_bytes()
    assert len(payload) == MAX_UPLOAD_BYTES + 1
