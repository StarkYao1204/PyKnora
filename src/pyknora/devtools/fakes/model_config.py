"""Deterministic in-memory FakeModelConfigPort aligned with ModelConfigPort protocol."""

from __future__ import annotations

from uuid import UUID

from pyknora.devtools.compat.dtos import EmbeddingMigrationPlan, ModelRuntime
from pyknora.devtools.compat.enums import ModelConfigStatus, ModelType
from pyknora.devtools.compat.errors import DomainError
from pyknora.devtools.fakes.faults import FaultInjector


class FakeModelConfigPort:
    """Deterministic Fake implementing ModelConfigPort (focused on EMBEDDING configs)."""

    def __init__(self, fault_injector: FaultInjector | None = None) -> None:
        self._faults = fault_injector or FaultInjector()
        self._configs: dict[UUID, ModelRuntime] = {}
        self._statuses: dict[UUID, ModelConfigStatus] = {}
        self._active: dict[tuple[UUID, ModelType], UUID] = {}
        self._plans: dict[UUID, EmbeddingMigrationPlan] = {}

    def register_config(
        self,
        runtime: ModelRuntime,
        *,
        status: ModelConfigStatus = ModelConfigStatus.DRAFT,
    ) -> None:
        self._configs[runtime.model_config_id] = runtime
        self._statuses[runtime.model_config_id] = status
        if status == ModelConfigStatus.ACTIVE:
            self.activate_config(runtime.workspace_id, runtime.model_type, runtime.model_config_id)

    def activate_config(
        self,
        workspace_id: UUID,
        model_type: ModelType,
        model_config_id: UUID,
    ) -> None:
        runtime = self._configs.get(model_config_id)
        if runtime is None or runtime.workspace_id != workspace_id:
            raise DomainError("NOT_FOUND", "Model config not found in workspace.")
        if runtime.model_type != model_type:
            raise DomainError("INVALID_STATE", "Model config type mismatch.")
        if model_type == ModelType.EMBEDDING and runtime.embedding_dimension is None:
            raise DomainError(
                "MODEL_PROBE_REQUIRED",
                "Embedding config must be probed with dimension before activation.",
            )
        prev_id = self._active.get((workspace_id, model_type))
        if prev_id is not None and prev_id != model_config_id:
            self._statuses[prev_id] = ModelConfigStatus.RETIRED
        self._active[(workspace_id, model_type)] = model_config_id
        self._statuses[model_config_id] = ModelConfigStatus.ACTIVE

    def register_migration_plan(self, plan: EmbeddingMigrationPlan) -> None:
        self._plans[plan.plan_id] = plan

    async def switch_active(
        self,
        workspace_id: UUID,
        model_type: ModelType,
        model_config_id: UUID,
        tx: object,
    ) -> None:
        """同事务切换的 Fake：忽略 tx，直接复用内存里的启用逻辑。"""
        del tx
        self.activate_config(workspace_id, model_type, model_config_id)

    def get_active_config_id(self, workspace_id: UUID, model_type: ModelType) -> UUID | None:
        return self._active.get((workspace_id, model_type))

    def get_status(self, model_config_id: UUID) -> ModelConfigStatus | None:
        return self._statuses.get(model_config_id)

    async def get_runtime(
        self,
        workspace_id: UUID,
        model_type: ModelType,
        migration_plan: EmbeddingMigrationPlan | None = None,
    ) -> ModelRuntime:
        self._faults.maybe_trigger("ModelConfigPort", "get_runtime")
        if migration_plan is not None:
            if model_type != ModelType.EMBEDDING:
                raise DomainError("INVALID_STATE", "Migration plan is only valid for EMBEDDING.")
            if migration_plan.workspace_id != workspace_id:
                raise DomainError("FORBIDDEN", "Migration plan belongs to another workspace.")
            registered = self._plans.get(migration_plan.plan_id)
            if registered is None or registered.to_config_id != migration_plan.to_config_id:
                raise DomainError("INVALID_STATE", "Unrecognized or mismatched migration plan.")
            target = self._configs.get(migration_plan.to_config_id)
            if target is None or target.workspace_id != workspace_id:
                raise DomainError("NOT_FOUND", "Target embedding config not found.")
            return target

        active_id = self._active.get((workspace_id, model_type))
        if active_id is None:
            raise DomainError(
                "MODEL_PROBE_REQUIRED",
                f"No active {model_type.value} config for workspace.",
            )
        return self._configs[active_id]
