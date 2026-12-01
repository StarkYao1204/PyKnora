"""Tests for dual-tenant seed invariants, idempotency, and document fixture hashes."""

from __future__ import annotations

import json
import subprocess
import sys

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
    assert first.revoked_grant_count >= 1
    assert "TestPassword" not in first.model_dump_json()


def test_tenant_seed_validator_rejects_broken_cross_tenant_grant() -> None:
    dataset = load_tenant_seed_dataset()
    ws_b = dataset.workspace_by_key("tenant_b").workspace_id
    broken_grant = dataset.kb_grants[0].model_copy(update={"workspace_id": ws_b})
    broken = dataset.model_copy(
        update={"kb_grants": (broken_grant, *dataset.kb_grants[1:])}
    )
    with pytest.raises(ValueError, match="crosses tenant boundary"):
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
