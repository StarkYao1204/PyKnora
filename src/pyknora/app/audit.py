"""尽力而为的审计写入器。

模块服务只依赖 ``contracts.runtime.AuditPort``；本实现由装配层创建，
把审计事件写进 ``audit_events``。任何写入失败只记日志，绝不影响主流程（Q18 A）。
"""

from __future__ import annotations

import logging
import uuid

from pyknora.contracts.enums import AuditOutcome
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.runtime import AuditEventInput, RunPort

logger = logging.getLogger(__name__)


class BestEffortAudit:
    def __init__(self, run: RunPort) -> None:
        self._run = run

    async def record(
        self,
        ctx: AuthContext,
        action: str,
        outcome: AuditOutcome,
        *,
        target_type: str,
        target_id: uuid.UUID | None = None,
        run_id: uuid.UUID | None = None,
        reason_code: str | None = None,
    ) -> None:
        try:
            await self._run.audit(
                AuditEventInput(
                    context=ctx,
                    action=action,
                    outcome=outcome,
                    target_type=target_type,
                    target_id=target_id,
                    run_id=run_id,
                    reason_code=reason_code,
                )
            )
        except Exception:  # noqa: BLE001 - 审计是旁路，失败只记日志
            logger.warning("审计写入失败：action=%s target=%s", action, target_type, exc_info=True)
