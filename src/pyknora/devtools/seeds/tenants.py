"""Dual-tenant three-role seed dataset, invariant validator, and memory/API runner CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from pyknora.devtools.compat.enums import GrantLevel, Role
from pyknora.devtools.fakes.authz import FakeAuthzPort
from pyknora.devtools.seeds.fixtures import repo_root

if TYPE_CHECKING:
    from pyknora.devtools.client.rest_client import PyKnoraTestClient


class SeedWorkspace(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    workspace_id: UUID
    name: str


class SeedUser(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    user_id: UUID
    username: str
    display_name: str
    test_password: str


class SeedMembership(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    user_id: UUID
    role: Role
    can_create_kb: bool


class SeedKb(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    kb_id: UUID
    workspace_id: UUID
    name: str
    description: str


class SeedKbGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    kb_id: UUID
    user_id: UUID
    level: GrantLevel
    revoked: bool = False


class TenantSeedDataset(BaseModel):
    """Read-only versioned dual-tenant three-role seed dataset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_version: str
    description: str
    workspaces: tuple[SeedWorkspace, ...]
    users: tuple[SeedUser, ...]
    memberships: tuple[SeedMembership, ...]
    initial_kbs: tuple[SeedKb, ...]
    kb_grants: tuple[SeedKbGrant, ...]

    def workspace_by_key(self, key: str) -> SeedWorkspace:
        for ws in self.workspaces:
            if ws.key == key:
                return ws
        raise KeyError(f"Unknown workspace key: {key}")

    def user_by_key(self, key: str) -> SeedUser:
        for user in self.users:
            if user.key == key:
                return user
        raise KeyError(f"Unknown user key: {key}")

    def kb_by_key(self, key: str) -> SeedKb:
        for kb in self.initial_kbs:
            if kb.key == key:
                return kb
        raise KeyError(f"Unknown kb key: {key}")


class SeedSummary(BaseModel):
    """Sanitized summary returned after seeding (never includes passwords)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: str
    dataset_version: str
    workspace_count: int
    user_count: int
    membership_count: int
    active_grant_count: int
    revoked_grant_count: int
    workspace_ids: tuple[str, ...]


def default_tenants_seed_path() -> Path:
    return repo_root() / "test-fixtures" / "tenants" / "tenants_v1.json"


def load_tenant_seed_dataset(path: Path | None = None) -> TenantSeedDataset:
    """Load and validate dual-tenant seed dataset from JSON."""
    target = default_tenants_seed_path() if path is None else path
    raw = json.loads(target.read_text(encoding="utf-8"))
    dataset = TenantSeedDataset.model_validate(raw)
    validate_tenant_seed_invariants(dataset)
    return dataset


def validate_tenant_seed_invariants(dataset: TenantSeedDataset) -> None:
    """Enforce mandatory multi-tenant and role invariants on the seed dataset."""
    ws_ids = {ws.workspace_id for ws in dataset.workspaces}
    if len(ws_ids) < 2 or len(ws_ids) != len(dataset.workspaces):
        raise ValueError("Seed dataset must define at least two distinct workspaces.")

    user_ids = {u.user_id for u in dataset.users}
    usernames = {u.username for u in dataset.users}
    if len(user_ids) != len(dataset.users) or len(usernames) != len(dataset.users):
        raise ValueError("Seed users must have unique user_id and username values.")

    roles_present: set[Role] = set()
    user_ws_roles: dict[UUID, dict[UUID, Role]] = {}
    membership_pairs: set[tuple[UUID, UUID]] = set()
    for m in dataset.memberships:
        if m.workspace_id not in ws_ids:
            raise ValueError(
                f"Membership references unknown workspace_id: {m.workspace_id}"
            )
        if m.user_id not in user_ids:
            raise ValueError(f"Membership references unknown user_id: {m.user_id}")
        pair = (m.workspace_id, m.user_id)
        if pair in membership_pairs:
            raise ValueError(
                f"Duplicate membership for (workspace_id, user_id): {pair}"
            )
        membership_pairs.add(pair)
        roles_present.add(m.role)
        user_ws_roles.setdefault(m.user_id, {})[m.workspace_id] = m.role

    required_roles = {Role.WORKSPACE_ADMIN, Role.CONTRIBUTOR, Role.KNOWLEDGE_USER}
    if not required_roles.issubset(roles_present):
        raise ValueError(
            f"Seed dataset missing roles: {required_roles - roles_present}"
        )

    has_cross_tenant_diff = any(
        Role.WORKSPACE_ADMIN in ws_roles.values()
        and Role.KNOWLEDGE_USER in ws_roles.values()
        for ws_roles in user_ws_roles.values()
    )
    if not has_cross_tenant_diff:
        raise ValueError(
            "Seed dataset must include a user who is WORKSPACE_ADMIN in one tenant "
            "and KNOWLEDGE_USER in another."
        )

    kb_owner: dict[UUID, UUID] = {}
    for kb in dataset.initial_kbs:
        if kb.workspace_id not in ws_ids:
            raise ValueError(
                f"Initial KB references unknown workspace_id: {kb.workspace_id}"
            )
        if kb.kb_id in kb_owner:
            raise ValueError(f"Duplicate initial kb_id: {kb.kb_id}")
        kb_owner[kb.kb_id] = kb.workspace_id

    revoked_count = 0
    for g in dataset.kb_grants:
        if kb_owner.get(g.kb_id) != g.workspace_id:
            raise ValueError(f"KB grant crosses tenant boundary for kb_id={g.kb_id}")
        if (g.workspace_id, g.user_id) not in membership_pairs:
            raise ValueError(
                f"KB grant references non-member user_id={g.user_id} in workspace={g.workspace_id}"
            )
        if g.revoked:
            revoked_count += 1

    if revoked_count < 1:
        raise ValueError("Seed dataset must contain at least one revoked grant sample.")


def seed_into_fake_authz(
    dataset: TenantSeedDataset,
    authz: FakeAuthzPort,
) -> SeedSummary:
    """Idempotently load dual-tenant seed dataset into FakeAuthzPort."""
    validate_tenant_seed_invariants(dataset)
    for ws in dataset.workspaces:
        authz.register_workspace(ws.workspace_id)
    for m in dataset.memberships:
        authz.set_member(
            m.workspace_id,
            m.user_id,
            m.role,
            can_create_kb=m.can_create_kb,
        )
    for kb in dataset.initial_kbs:
        authz.register_kb(kb.workspace_id, kb.kb_id)

    active_grants = 0
    revoked_grants = 0
    for g in dataset.kb_grants:
        if g.revoked:
            authz.revoke_grant(g.workspace_id, g.kb_id, g.user_id)
            revoked_grants += 1
        else:
            authz.set_grant(g.workspace_id, g.kb_id, g.user_id, g.level)
            active_grants += 1

    return SeedSummary(
        mode="memory",
        dataset_version=dataset.dataset_version,
        workspace_count=len(dataset.workspaces),
        user_count=len(dataset.users),
        membership_count=len(dataset.memberships),
        active_grant_count=active_grants,
        revoked_grant_count=revoked_grants,
        workspace_ids=tuple(str(ws.workspace_id) for ws in dataset.workspaces),
    )


class TenantBootstrapAdapter:
    """API-level idempotent tenant seed runner (never writes business tables directly)."""

    def __init__(self, bootstrap_endpoint: str | None = None) -> None:
        self._bootstrap_endpoint = bootstrap_endpoint or os.environ.get(
            "PYKNORA_BOOTSTRAP_ENDPOINT"
        )

    async def apply(
        self,
        dataset: TenantSeedDataset,
        client: PyKnoraTestClient,
    ) -> SeedSummary:
        """Synchronize memberships and grants via public REST API or A's bootstrap endpoint."""
        validate_tenant_seed_invariants(dataset)
        if self._bootstrap_endpoint:
            payload = {
                "dataset_version": dataset.dataset_version,
                "workspaces": [w.model_dump(mode="json") for w in dataset.workspaces],
                "users": [u.model_dump(mode="json") for u in dataset.users],
                "memberships": [m.model_dump(mode="json") for m in dataset.memberships],
                "initial_kbs": [k.model_dump(mode="json") for k in dataset.initial_kbs],
            }
            resp = await client.request(
                "POST",
                self._bootstrap_endpoint,
                json=payload,
                step="seed.bootstrap",
            )
            if resp.status_code not in (200, 201, 204):
                raise RuntimeError(
                    f"Bootstrap endpoint failed with status={resp.status_code} "
                    f"request_id={resp.request_id}"
                )

        # Synchronize grants as each workspace admin via public REST API.
        admins_by_ws: dict[UUID, SeedUser] = {}
        users_by_id = {u.user_id: u for u in dataset.users}
        for m in dataset.memberships:
            if m.role == Role.WORKSPACE_ADMIN and m.workspace_id not in admins_by_ws:
                admins_by_ws[m.workspace_id] = users_by_id[m.user_id]

        active_grants = 0
        revoked_grants = 0
        for ws in dataset.workspaces:
            admin = admins_by_ws[ws.workspace_id]
            login_res = await client.login(
                admin.username, admin.test_password, step=f"seed.login.{ws.key}"
            )
            if login_res.status_code != 200:
                raise RuntimeError(
                    f"Admin login failed for {admin.username}: status={login_res.status_code} "
                    f"request_id={login_res.request_id}. "
                    "Ensure A's tenant bootstrap has been executed first."
                )

            for g in dataset.kb_grants:
                if g.workspace_id != ws.workspace_id:
                    continue
                if g.revoked:
                    res = await client.revoke_kb(
                        g.workspace_id, g.kb_id, g.user_id, step="seed.revoke_grant"
                    )
                    if res.status_code not in (200, 404):
                        raise RuntimeError(
                            f"Failed to revoke grant: status={res.status_code} "
                            f"request_id={res.request_id}"
                        )
                    revoked_grants += 1
                else:
                    res = await client.grant_kb(
                        g.workspace_id,
                        g.kb_id,
                        g.user_id,
                        g.level,
                        step="seed.set_grant",
                    )
                    if res.status_code != 200:
                        raise RuntimeError(
                            f"Failed to set grant: status={res.status_code} "
                            f"request_id={res.request_id}"
                        )
                    active_grants += 1
            await client.logout(step=f"seed.logout.{ws.key}")

        return SeedSummary(
            mode="api",
            dataset_version=dataset.dataset_version,
            workspace_count=len(dataset.workspaces),
            user_count=len(dataset.users),
            membership_count=len(dataset.memberships),
            active_grant_count=active_grants,
            revoked_grant_count=revoked_grants,
            workspace_ids=tuple(str(ws.workspace_id) for ws in dataset.workspaces),
        )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m pyknora.devtools.seeds.tenants",
        description="Load dual-tenant three-role seeds in memory or via REST API.",
    )
    parser.add_argument(
        "--mode",
        choices=("memory", "api"),
        default="memory",
        help="memory: verify & load into FakeAuthzPort; api: apply via REST API.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("PYKNORA_BASE_URL", "http://127.0.0.1:8000"),
        help="Target API base URL when --mode api is selected.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Optional override path to tenants JSON file.",
    )
    return parser.parse_args(argv)


async def _run_api_mode(dataset: TenantSeedDataset, base_url: str) -> SeedSummary:
    from pyknora.devtools.client.rest_client import PyKnoraTestClient

    async with PyKnoraTestClient.from_base_url(base_url) as client:
        adapter = TenantBootstrapAdapter()
        return await adapter.apply(dataset, client)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for pyknora.devtools.seeds.tenants."""
    args = _parse_args(argv)
    dataset = load_tenant_seed_dataset(args.dataset)
    if args.mode == "memory":
        summary = seed_into_fake_authz(dataset, FakeAuthzPort())
    else:
        summary = asyncio.run(_run_api_mode(dataset, args.base_url))
    print(summary.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
