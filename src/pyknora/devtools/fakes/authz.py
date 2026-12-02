"""Deterministic in-memory FakeAuthzPort aligned with AuthzPort protocol."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

from pyknora.devtools.compat.dtos import (
    AuthContext,
    AuthorizedScope,
    AuthPrincipal,
    KbGrantView,
)
from pyknora.devtools.compat.enums import GRANT_ORDER, GrantLevel, Role
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector

_RECHECK_NS = UUID("6b9f6e30-2a4f-4a7b-9e77-000000000001")


@dataclass(frozen=True, slots=True)
class MemberRecord:
    """In-memory workspace member record."""

    workspace_id: UUID
    user_id: UUID
    role: Role
    can_create_kb: bool = False


class FakeAuthzPort:
    """Deterministic Fake implementing AuthzPort with strict tenant & grant isolation."""

    def __init__(self, fault_injector: FaultInjector | None = None) -> None:
        self._faults = fault_injector or FaultInjector()
        self._workspaces: set[UUID] = set()
        self._deleted_workspaces: set[UUID] = set()
        self._members: dict[tuple[UUID, UUID], MemberRecord] = {}
        self._kb_owners: dict[UUID, UUID] = {}  # kb_id -> workspace_id
        self._kb_grants: dict[tuple[UUID, UUID, UUID], GrantLevel] = {}

    def register_workspace(self, workspace_id: UUID) -> None:
        self._workspaces.add(workspace_id)
        self._deleted_workspaces.discard(workspace_id)

    def delete_workspace(self, workspace_id: UUID) -> None:
        self._deleted_workspaces.add(workspace_id)

    def register_kb(self, workspace_id: UUID, kb_id: UUID) -> None:
        self.register_workspace(workspace_id)
        self._kb_owners[kb_id] = workspace_id

    def unregister_kb(self, kb_id: UUID) -> None:
        self._kb_owners.pop(kb_id, None)
        keys = [k for k in self._kb_grants if k[1] == kb_id]
        for k in keys:
            del self._kb_grants[k]

    def set_member(
        self,
        workspace_id: UUID,
        user_id: UUID,
        role: Role,
        *,
        can_create_kb: bool = False,
    ) -> None:
        self.register_workspace(workspace_id)
        effective_create = role == Role.WORKSPACE_ADMIN or (
            role == Role.CONTRIBUTOR and can_create_kb
        )
        self._members[(workspace_id, user_id)] = MemberRecord(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            can_create_kb=effective_create,
        )

    def revoke_member(self, workspace_id: UUID, user_id: UUID) -> None:
        self._members.pop((workspace_id, user_id), None)
        keys = [k for k in self._kb_grants if k[0] == workspace_id and k[2] == user_id]
        for k in keys:
            del self._kb_grants[k]

    def set_grant(
        self,
        workspace_id: UUID,
        kb_id: UUID,
        user_id: UUID,
        level: GrantLevel,
    ) -> None:
        if (workspace_id, user_id) not in self._members:
            raise DomainError("FORBIDDEN", "Member does not belong to workspace.")
        if self._kb_owners.get(kb_id) != workspace_id:
            raise DomainError("FORBIDDEN", "Knowledge base does not belong to workspace.")
        self._kb_grants[(workspace_id, kb_id, user_id)] = level

    def revoke_grant(self, workspace_id: UUID, kb_id: UUID, user_id: UUID) -> None:
        self._kb_grants.pop((workspace_id, kb_id, user_id), None)

    def list_workspace_grants(self, workspace_id: UUID, kb_id: UUID) -> list[KbGrantView]:
        return [
            KbGrantView(workspace_id=ws, kb_id=k, user_id=u, level=lvl)
            for (ws, k, u), lvl in sorted(self._kb_grants.items())
            if ws == workspace_id and k == kb_id
        ]

    def get_member(self, workspace_id: UUID, user_id: UUID) -> MemberRecord | None:
        return self._members.get((workspace_id, user_id))

    async def resolve(
        self,
        principal: AuthPrincipal,
        workspace_id: UUID,
        request_id: UUID,
    ) -> AuthContext:
        self._faults.maybe_trigger("AuthzPort", "resolve")
        if workspace_id not in self._workspaces or workspace_id in self._deleted_workspaces:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")
        member = self._members.get((workspace_id, principal.user_id))
        if member is None:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")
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
        if not deduped:
            raise DomainError("INVALID_REQUEST", "kb_ids must not be empty.")
        if ctx.workspace_id not in self._workspaces or ctx.workspace_id in self._deleted_workspaces:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")

        if ctx.actor_type == "SERVICE":
            for kb_id in deduped:
                if self._kb_owners.get(kb_id) != ctx.workspace_id:
                    raise DomainError("FORBIDDEN", "Access to knowledge base is forbidden.")
            return AuthorizedScope(context=ctx, kb_ids=deduped, action=action)

        member = self._members.get((ctx.workspace_id, ctx.actor_id))
        if member is None:
            raise DomainError("FORBIDDEN", "Access to workspace is forbidden.")

        required_rank = GRANT_ORDER[action.value]
        for kb_id in deduped:
            if self._kb_owners.get(kb_id) != ctx.workspace_id:
                raise DomainError("FORBIDDEN", "Access to knowledge base is forbidden.")
            if member.role == Role.WORKSPACE_ADMIN:
                continue
            if member.role == Role.KNOWLEDGE_USER and action != GrantLevel.READ:
                raise DomainError("FORBIDDEN", "Insufficient role permissions.")
            grant = self._kb_grants.get((ctx.workspace_id, kb_id, ctx.actor_id))
            if grant is None or GRANT_ORDER[grant.value] < required_rank:
                raise DomainError("FORBIDDEN", "Insufficient knowledge base grant.")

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
        member = self._members.get((workspace_id, user_id))
        if member is None or workspace_id in self._deleted_workspaces:
            raise DomainError("FORBIDDEN", "Actor no longer holds access in workspace.")
        recheck_ctx = AuthContext(
            request_id=uuid5(_RECHECK_NS, f"{workspace_id}:{user_id}:{action.value}"),
            actor_type="USER",
            actor_id=user_id,
            workspace_id=workspace_id,
            role=member.role,
            auth_session_id=None,
        )
        return await self.require_kbs(recheck_ctx, kb_ids, action)

    async def grant_creator(
        self,
        ctx: AuthContext,
        kb_id: UUID,
        tx: Any = None,
    ) -> KbGrantView:
        del tx
        self._faults.maybe_trigger("AuthzPort", "grant_creator")
        member = self._members.get((ctx.workspace_id, ctx.actor_id))
        if member is None or not member.can_create_kb:
            raise DomainError("FORBIDDEN", "Actor is not allowed to create knowledge bases.")
        self.register_kb(ctx.workspace_id, kb_id)
        self._kb_grants[(ctx.workspace_id, kb_id, ctx.actor_id)] = GrantLevel.MANAGE
        return KbGrantView(
            workspace_id=ctx.workspace_id,
            kb_id=kb_id,
            user_id=ctx.actor_id,
            level=GrantLevel.MANAGE,
        )

    async def require_can_create_knowledge_base(
        self,
        ctx: AuthContext,
        tx: Any = None,
    ) -> None:
        del tx
        self._faults.maybe_trigger("AuthzPort", "require_can_create_knowledge_base")
        member = self._members.get((ctx.workspace_id, ctx.actor_id))
        if member is None or not member.can_create_kb:
            raise DomainError("FORBIDDEN", "Actor is not allowed to create knowledge bases.")
