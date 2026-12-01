"""Dual-tenant seed loaders and read-only document fixture helpers."""

from __future__ import annotations

from typing import Any

from pyknora.devtools.seeds.fixtures import (
    MAX_UPLOAD_BYTES,
    DocumentFixture,
    DocumentManifest,
    compute_sha256,
    default_documents_dir,
    generate_oversized_bytes,
    load_document_fixtures,
    repo_root,
    verify_document_fixture_hashes,
)

_TENANT_EXPORTS = frozenset(
    {
        "SeedKb",
        "SeedKbGrant",
        "SeedMembership",
        "SeedSummary",
        "SeedUser",
        "SeedWorkspace",
        "TenantBootstrapAdapter",
        "TenantSeedDataset",
        "default_tenants_seed_path",
        "load_tenant_seed_dataset",
        "seed_into_fake_authz",
        "validate_tenant_seed_invariants",
    }
)


def __getattr__(name: str) -> Any:
    """Lazy-load tenant helpers so `python -m pyknora.devtools.seeds.tenants` emits no warning."""
    if name in _TENANT_EXPORTS:
        from pyknora.devtools.seeds import tenants

        return getattr(tenants, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "MAX_UPLOAD_BYTES",
    "DocumentFixture",
    "DocumentManifest",
    "SeedKb",
    "SeedKbGrant",
    "SeedMembership",
    "SeedSummary",
    "SeedUser",
    "SeedWorkspace",
    "TenantBootstrapAdapter",
    "TenantSeedDataset",
    "compute_sha256",
    "default_documents_dir",
    "default_tenants_seed_path",
    "generate_oversized_bytes",
    "load_document_fixtures",
    "load_tenant_seed_dataset",
    "repo_root",
    "seed_into_fake_authz",
    "validate_tenant_seed_invariants",
    "verify_document_fixture_hashes",
]
