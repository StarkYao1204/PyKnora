# runtime · 运行记录与审计

## 职责

**运行记录**（`adapters/run.py`、`models.py` 的 `Run`）

- 每次问答对应一条 `runs` 记录。`finish` 是条件更新（仅 `RUNNING` 可终结），保证并发下终态唯一：`RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT`。
- `cancel_requested` 只落库取消意图，不直接改终态。
- API 启动时把上一进程遗留的 `RUNNING` 记录收敛为 `FAILED`（单实例口径）。

**审计**（`models.py` 的 `AuditEvent`）

- `audit()` 把审计事件按字段白名单写入 `audit_events`，动作名必须是 `UPPER_SNAKE_CASE`。
- 写入的事件：登录成败与限流、越权拒绝、知识库增改删、成员变更、模型配置启用与切换、代次激活 / 回滚、迁移发起、检索参数修改。
- 审计是旁路：装配层的 `BestEffortAudit`（`app/audit.py`）吞掉写入失败，不影响主流程。

**查询**（`service.py`、`repository.py`）

- 运行详情：本人或管理员可见。
- 审计列表：仅管理员，keyset 分页，支持按运行号、动作、时间区间（起始包含、结束不包含）筛选。

**证据快照**（`evidence.py`）

- 命令行导出 `runs` / `audit_events` 的计数快照：`python -m pyknora.modules.runtime.evidence --run-id <名称> --out dist/evidence`。

## 对外

- 类型与端口：`contracts/runtime.py`（`ExecutionBudget`、`RunStartSpec` / `RunOutcome` / `RunView`、`AuditEventInput` / `AuditEventView`、`CancelSignal`、`RunPort`、`AuditPort`）。
- 路由（`/api/v1/workspaces/{w}`）：

| 路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET /runs/{run_id}` | 本人或管理员 | 运行记录 |
| `GET /audit-events` | 管理员 | 审计事件分页 |

## 测试

```powershell
uv run pytest src/pyknora/modules/runtime
```

跨工作区的运行与审计隔离见 `integration-tests/scenarios/s01_tenant_isolation/`。
