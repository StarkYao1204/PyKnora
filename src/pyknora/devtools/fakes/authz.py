"""Deterministic in-memory FakeAuthzPort aligned with the two-role AuthzPort protocol.

Mirrors ``modules/identity/adapters/authz.py``:
- the workspace must exist and not be deleted, the member must exist and be enabled;
- a knowledge base that exists in another workspace is forbidden (403);
- a knowledge base that was never registered, or was unregistered, reads as not found (404);
- WORKSPACE_ADMIN holds MANAGE, USER holds READ and WRITE, MANAGE is admin-only;
- only admins may create knowledge bases.
Library-level knowledge grants do not exist any more.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

from pyknora.devtools.compat.dtos import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
)
from pyknora.devtools.compat.enums import GRANT_ORDER, GrantLevel, Role
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector

_RECHECK_NS = UUID("6b9f6e30-2a4f-4a7b-9e77-000000000001")


def level_of(role: Role | None) -> GrantLevel | None:
    """Same rule as the real adapter: admins MANAGE, users WRITE (which includes READ)."""
    if role == Role.WORKSPACE_ADMIN:
        return GrantLevel.MANAGE
    if role == Role.USER:
        return GrantLevel.WRITE
    return None


@dataclass(frozen=True, slots=True)
class MemberRecord:
    """In-memory workspace member record."""

    workspace_id: UUID
    user_id: UUID
    role: Role
    enabled: bool = True


class FakeAuthzPort:
    """Deterministic Fake implementing AuthzPort with strict tenant isolation."""

    def __init__(self, fault_injector: FaultInjector | None = None) -> None:
        self._faults = fault_injector or FaultInjector()
        self._workspaces: set[UUID] = set()
        self._deleted_workspaces: set[UUID] = set()
        self._members: dict[tuple[UUID, UUID], MemberRecord] = {}
        self._kb_owners: dict[UUID, UUID] = {}  # kb_id -> workspace_id
        self._deleted_kbs: set[UUID] = set()

    # ── fixture helpers ────────────────────────────────────────────────

    def register_workspace(self, workspace_id: UUID) -> None:
        self._workspaces.add(workspace_id)
        self._deleted_workspaces.discard(workspace_id)

    def delete_workspace(self, workspace_id: UUID) -> None:
        self._deleted_workspaces.add(workspace_id)

    def register_kb(self, workspace_id: UUID, kb_id: UUID) -> None:
        self.register_workspace(workspace_id)
        self._kb_owners[kb_id] = workspace_id
        self._deleted_kbs.discard(kb_id)

    def unregister_kb(self, kb_id: UUID) -> None:
        """Knowledge base deleted or gone: later access reads as not found."""
        self._kb_owners.pop(kb_id, None)
        self._deleted_kbs.add(kb_id)

    def set_member(self, workspace_id: UUID, user_id: UUID, role: Role) -> None:
        self.register_workspace(workspace_id)
        self._members[(workspace_id, user_id)] = MemberRecord(
            workspace_id=workspace_id, user_id=user_id, role=role, enabled=True
        )

    def set_member_enabled(self, workspace_id: UUID, user_id: UUID, *, enabled: bool) -> None:
        key = (workspace_id, user_id)
        if key in self._members:
            self._members[key] = MemberRecord(
                workspace_id=workspace_id,
                user_id=user_id,
                role=self._members[key].role,
                enabled=enabled,
            )

    def revoke_member(self, workspace_id: UUID, user_id: UUID) -> None:
        """Removing a member disables the membership; it can be re-enabled later."""
        self.set_member_enabled(workspace_id, user_id, enabled=False)

    def get_member(self, workspace_id: UUID, user_id: UUID) -> MemberRecord | None:
        return self._members.get((workspace_id, user_id))

    # ── AuthzPort ──────────────────────────────────────────────────────

    def _member(self, workspace_id: UUID, user_id: UUID) -> MemberRecord:
        if workspace_id not in self._workspaces or workspace_id in self._deleted_workspaces:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")
        member = self._members.get((workspace_id, user_id))
        if member is None or not member.enabled:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")
        return member

    async def resolve(
        self,
        principal: AuthPrincipal,
        workspace_id: UUID,
        request_id: UUID,
    ) -> AuthContext:
        self._faults.maybe_trigger("AuthzPort", "resolve")
        member = self._member(workspace_id, principal.user_id)
        return AuthContext(
            request_id=request_id,
            actor_type="USER",
            actor_id=principal.user_id,
            workspace_id=workspace_id,
            role=member.role,
            auth_session_id=principal.auth_session_id,
        )

    async def require_kbs(
        self,
        ctx: AuthContext,
        kb_ids: Sequence[UUID],
        action: GrantLevel,
    ) -> AuthorizedScope:
        self._faults.maybe_trigger("AuthzPort", "require_kbs")
        deduped = tuple(dict.fromkeys(kb_ids))
        if ctx.actor_type == "SERVICE":
            for kb_id in deduped:
                if self._kb_owners.get(kb_id) != ctx.workspace_id:
                    raise DomainError("FORBIDDEN", "Access to knowledge base is forbidden.")
            return AuthorizedScope(context=ctx, kb_ids=deduped, action=action)

        member = self._member(ctx.workspace_id, ctx.actor_id)
        ctx = ctx.model_copy(update={"role": member.role})
        for kb_id in deduped:
            owner = self._kb_owners.get(kb_id)
            if owner is None or kb_id in self._deleted_kbs:
                # Same rule as the real adapter: a missing knowledge base reads as not found.
                raise DomainError("NOT_FOUND", "Knowledge base does not exist.")
            if owner != ctx.workspace_id:
                raise DomainError("FORBIDDEN", "Access to knowledge base is forbidden.")
        granted = level_of(member.role)
        if granted is None or GRANT_ORDER[granted.value] < GRANT_ORDER[action.value]:
            raise DomainError("FORBIDDEN", "Insufficient role permissions.")
        return AuthorizedScope(context=ctx, kb_ids=deduped, action=action)

    async def recheck_actor(
        self,
        workspace_id: UUID,
        user_id: UUID,
        kb_ids: Sequence[UUID],
        action: GrantLevel,
        tx: Any = None,
    ) -> AuthorizedScope:
        del tx
        self._faults.maybe_trigger("AuthzPort", "recheck_actor")
        member = self._member(workspace_id, user_id)
        recheck_ctx = AuthContext(
            request_id=uuid5(_RECHECK_NS, f"{workspace_id}:{user_id}:{action.value}"),
            actor_type="USER",
            actor_id=user_id,
            workspace_id=workspace_id,
            role=member.role,
            auth_session_id=None,
        )
        return await self.require_kbs(recheck_ctx, kb_ids, action)

    async def require_can_create_knowledge_base(
        self,
        ctx: AuthContext,
        tx: Any = None,
    ) -> None:
        del tx
        self._faults.maybe_trigger("AuthzPort", "require_can_create_knowledge_base")
        member = self._member(ctx.workspace_id, ctx.actor_id)
        if member.role != Role.WORKSPACE_ADMIN:
            raise DomainError("FORBIDDEN", "Actor is not allowed to create knowledge bases.")
