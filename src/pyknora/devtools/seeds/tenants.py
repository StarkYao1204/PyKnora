"""Dual-workspace two-role seed dataset, invariant validator, and memory/API runner CLI.

The dataset is synthetic and strictly non-production. It exercises the invariants of the
permission model: one account belongs to exactly one workspace, every workspace keeps at
least one enabled admin, and disabled memberships are represented.
"""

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

from pyknora.devtools.compat.enums import Role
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
    """一个账号只属一个工作区；``enabled`` 为假表示被停用的成员样本。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    user_id: UUID
    role: Role
    enabled: bool = True


class SeedKb(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    kb_id: UUID
    workspace_id: UUID
    name: str
    description: str


class TenantSeedDataset(BaseModel):
    """Read-only versioned dual-workspace two-role seed dataset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_version: str
    description: str
    workspaces: tuple[SeedWorkspace, ...]
    users: tuple[SeedUser, ...]
    memberships: tuple[SeedMembership, ...]
    initial_kbs: tuple[SeedKb, ...]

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
    disabled_membership_count: int
    workspace_ids: tuple[str, ...]


def default_tenants_seed_path() -> Path:
    return repo_root() / "test-fixtures" / "tenants" / "tenants_v1.json"


def load_tenant_seed_dataset(path: Path | None = None) -> TenantSeedDataset:
    """Load and validate the seed dataset from JSON."""
    target = default_tenants_seed_path() if path is None else path
    raw = json.loads(target.read_text(encoding="utf-8"))
    dataset = TenantSeedDataset.model_validate(raw)
    validate_tenant_seed_invariants(dataset)
    return dataset


def validate_tenant_seed_invariants(dataset: TenantSeedDataset) -> None:
    """Enforce the invariants of the two-role, single-membership permission model."""
    ws_ids = {ws.workspace_id for ws in dataset.workspaces}
    if len(ws_ids) < 2 or len(ws_ids) != len(dataset.workspaces):
        raise ValueError("Seed dataset must define at least two distinct workspaces.")

    user_ids = {u.user_id for u in dataset.users}
    usernames = {u.username for u in dataset.users}
    if len(user_ids) != len(dataset.users) or len(usernames) != len(dataset.users):
        raise ValueError("Seed users must have unique user_id and username values.")

    roles_present: set[Role] = set()
    workspace_of_user: dict[UUID, UUID] = {}
    enabled_admins: dict[UUID, int] = {ws_id: 0 for ws_id in ws_ids}
    disabled = 0
    for m in dataset.memberships:
        if m.workspace_id not in ws_ids:
            raise ValueError(f"Membership references unknown workspace_id: {m.workspace_id}")
        if m.user_id not in user_ids:
            raise ValueError(f"Membership references unknown user_id: {m.user_id}")
        if m.user_id in workspace_of_user:
            raise ValueError(
                f"User {m.user_id} belongs to more than one workspace: "
                f"{workspace_of_user[m.user_id]} and {m.workspace_id}"
            )
        workspace_of_user[m.user_id] = m.workspace_id
        roles_present.add(m.role)
        if m.enabled and m.role == Role.WORKSPACE_ADMIN:
            enabled_admins[m.workspace_id] += 1
        if not m.enabled:
            disabled += 1

    if roles_present != {Role.WORKSPACE_ADMIN, Role.USER}:
        raise ValueError(
            f"Seed dataset must use both roles; found {sorted(r.value for r in roles_present)}"
        )
    without_admin = [ws_id for ws_id, count in enabled_admins.items() if count < 1]
    if without_admin:
        raise ValueError(f"Every workspace needs an enabled admin; missing in {without_admin}")
    if disabled < 1:
        raise ValueError("Seed dataset must contain at least one disabled membership sample.")

    kb_owner: dict[UUID, UUID] = {}
    for kb in dataset.initial_kbs:
        if kb.workspace_id not in ws_ids:
            raise ValueError(f"Initial KB references unknown workspace_id: {kb.workspace_id}")
        if kb.kb_id in kb_owner:
            raise ValueError(f"Duplicate initial kb_id: {kb.kb_id}")
        kb_owner[kb.kb_id] = kb.workspace_id


def _summary(dataset: TenantSeedDataset, mode: str) -> SeedSummary:
    return SeedSummary(
        mode=mode,
        dataset_version=dataset.dataset_version,
        workspace_count=len(dataset.workspaces),
        user_count=len(dataset.users),
        membership_count=len(dataset.memberships),
        disabled_membership_count=sum(1 for m in dataset.memberships if not m.enabled),
        workspace_ids=tuple(str(ws.workspace_id) for ws in dataset.workspaces),
    )


def seed_into_fake_authz(dataset: TenantSeedDataset, authz: FakeAuthzPort) -> SeedSummary:
    """Idempotently load the seed dataset into FakeAuthzPort."""
    validate_tenant_seed_invariants(dataset)
    for ws in dataset.workspaces:
        authz.register_workspace(ws.workspace_id)
    for m in dataset.memberships:
        authz.set_member(m.workspace_id, m.user_id, m.role)
        if not m.enabled:
            authz.set_member_enabled(m.workspace_id, m.user_id, enabled=False)
    for kb in dataset.initial_kbs:
        authz.register_kb(kb.workspace_id, kb.kb_id)
    return _summary(dataset, "memory")


class TenantBootstrapAdapter:
    """API-level idempotent seed runner (never writes business tables directly)."""

    def __init__(self, bootstrap_endpoint: str | None = None) -> None:
        self._bootstrap_endpoint = bootstrap_endpoint or os.environ.get(
            "PYKNORA_BOOTSTRAP_ENDPOINT"
        )

    async def apply(
        self,
        dataset: TenantSeedDataset,
        client: PyKnoraTestClient,
    ) -> SeedSummary:
        """Send the dataset to the bootstrap endpoint and verify each admin can log in."""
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

        # Verify: every enabled admin can log in to the workspace they administer.
        users_by_id = {u.user_id: u for u in dataset.users}
        for m in dataset.memberships:
            if not m.enabled or m.role != Role.WORKSPACE_ADMIN:
                continue
            admin = users_by_id[m.user_id]
            login_res = await client.login(admin.username, admin.test_password, step="seed.login")
            if login_res.status_code != 200:
                raise RuntimeError(
                    f"Admin login failed for {admin.username}: status={login_res.status_code} "
                    f"request_id={login_res.request_id}"
                )
            await client.logout(step="seed.logout")
        return _summary(dataset, "api")


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m pyknora.devtools.seeds.tenants",
        description="Load dual-workspace two-role seeds in memory or via REST API.",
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
