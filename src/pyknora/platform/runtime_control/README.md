# runtime_control · 运行记录、限额、取消与审计

> 所属：A 域 platform · 负责人 A

## 1. 职责

- 运行记录：`RUNNING` → `COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT`，终态唯一且不可回退。
- 执行预算与限额：输入长度、历史范围、证据 Token、LangGraph 步数、节点调用数、总时长。
- 取消意图：`POST /runs/{id}/cancel` 持久化意图，经 PostgreSQL `LISTEN` / `NOTIFY` 唤醒执行进程；通知只带运行标识，执行进程读取已存状态并以短间隔检查弥补丢失。
- 审计：字段白名单 + 错误摘要二次脱敏。

**不做：** 生成与流式内容（C）、入库任务执行（B）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/runs?status=&cursor=` | 运行列表 |
| `GET` | `/runs/{id}` | 运行详情（预算、终态、错误） |
| `POST` | `/runs/{id}/cancel` | 取消意图，幂等 |
| `GET` | `/audit-events` | 审计查询 |

约定：

- 终态只能由 `RUNNING` 进入一次；重复终结返回当前终态（幂等）。
- 完成、取消、超时抢占时只有一次终结生效（条件更新 `WHERE terminal_at IS NULL`）。
- 取消是**意图**；执行方确认前保持 `RUNNING`，确认后落 `CANCELLED` 并保留已发送内容。
- 审计不含凭据、API Key、受限文档正文、完整模型请求体。

## 3. 依赖

- 表：`runs`、`execution_audits`。
- 契约：`contracts/runtime.py`（`RunContext`、`RunOutcome`、`CancelSignal`、`AuditEvent`）。
- 端口：`RunPort` 提供给 C（B 可选）。

## 4. 技术栈

- PostgreSQL `LISTEN` / `NOTIFY`（asyncpg）；断线后按 `cancel_requested_at` 补读。
- SQLAlchemy 2.x async；唯一索引 + 条件更新保证终态只写一次。
- 脱敏：`shared/observability/redaction.py`。
- 测试：pytest + 临时 schema；并发事务模拟竞态。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/runtime_control/tests
```

- `test_run_terminal_state.py`：并发终结只有一次成功、超限拒绝、终态不可回退、`TIMEOUT` 路径。
- `test_cancel_notify.py`：通知丢失后的补读、重复取消幂等、取消后审计留痕、脱敏断言。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D11 | 运行记录、四终态、预算字段 |
| D11 | 取消意图 + `LISTEN/NOTIFY` + 补读 |
| D12+ | s06 取消/超限/唯一终态/审计 |

## 7. 验收标准

- s06 通过：点击停止后 **1 秒内**停止新增（AC-09.1/09.2）；超限请求被拒绝并留审计；并发终结只有一个终态。
- 重复取消、重复终结均幂等。
- 审计事件可查询且不含敏感内容。
- `RunPort` 在 C 的单测中可用 Fake 替换，接口一致。
