# runtime · M7 运行控制与安全审计

> 对应系统架构 M7 / PRD FR-008（执行上限、取消、运行记录与审计）。

## 职责

- 运行记录：`runs` 表、唯一终态（RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT，
  条件更新）、取消意图。
- 审计：`audit_events` 表、字段白名单、脱敏。
- `adapters/run.py`：`RunPort` 实现（start / finish / cancel_requested / audit）。
- **evidence.py**：运行与审计证据快照 CLI
  （`python -m pyknora.modules.runtime.evidence --run-id <id> --out dist/evidence`）。
- 取消的 LISTEN/NOTIFY 通知机制待实现（当前为意图落库 + 查询）。

## 对外

- 契约：`contracts/runtime.py`（ExecutionBudget / ExecutionContext / Run* / AuditEvent*、
  CancelSignal、RunPort）。
- 路由：`/workspaces/{workspace_id}/runs/{run_id}`、`/audit-events`。

## 测试

```powershell
uv run pytest src/pyknora/modules/runtime
```
