# runtime · M7 运行记录与审计

## 职责

- 运行记录：`runs` 表；唯一终态（`RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT`，
  条件更新）；启动时把遗留 RUNNING 收敛为 FAILED。
- 审计：`audit_events` 表、字段白名单；登录成败/限流、越权、建改删库、成员变更、
  模型配置启用与切换、代次激活/回滚、索引迁移发起。
- `adapters/run.py`：`RunPort` 实现（start / finish / cancel_requested / audit）；
  `app/audit.py` 的 `BestEffortAudit` 保证审计失败不影响主流程。
- 取消：进程内信号 + 取消意图落库（API 固定单进程；多实例需另选跨进程方案）。

## 对外

- 契约：`contracts/runtime.py`（`ExecutionBudget`、`Run*`、`AuditEvent*`、
  `CancelSignal`、`RunPort`）。
- 路由：`GET /workspaces/{w}/runs/{run_id}`、`GET /workspaces/{w}/audit-events`
  （管理员，支持 run_id / action / 时间区间筛选）。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/runtime
```
