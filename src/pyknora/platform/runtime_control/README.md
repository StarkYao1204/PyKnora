# runtime_control · 运行记录、限额、取消与审计

> 所属：A 域 platform · 负责人 A · 依据 01 §2.2、02 §2.2

## 1. 职责

- 运行记录：`RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT`，终态唯一、条件更新、不可回退。
- 执行预算：输入/历史/证据 Token、图步数、节点调用、总时长。
- 取消意图：`POST S/runs/{run_id}/cancellation` 持久化后 `LISTEN/NOTIFY`（只带 `run_id`），执行端重读并短间隔补读。
- 审计：`AuditEventInput/View`，字段白名单 + 二次脱敏。

**不做：** 生成与流式正文（C）、入库执行（B）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `W/runs/{run_id}` | `RunView`；ADM 见本租户脱敏元数据，本人发起者见自己的 |
| GET | `W/audit-events` | `Page<AuditEventView>`，按 `run_id`/`action`/`from_at`/`to_at` |
| POST | `S/runs/{run_id}/cancellation` | RUNNING → 202 `CancelView`；已终态 → 200 当前 `CancelView` |

约定：

- `RunView` 含 `run_id`、`request_id`、`workspace_id`、`kind`、`status`、`target_id`、`session_id`、`started_at`、`finished_at`、`failure`；RUNNING 时 `finished_at` 为空。
- `CancelView{run_id,status,cancel_requested}`；取消按运行 ID 天然幂等。
- 终态先落库再通知；完成/取消/超时抢占只有一次生效。
- 审计 `outcome = SUCCESS / DENIED / ERROR`；目标受限时只记录安全分类。

## 3. 依赖

- 表：`runs`、`audit_events`（迁移 `0001–0099`）。
- 契约：`contracts/runtime.py`（`ExecutionBudget`、`ExecutionContext`、`RunStartSpec/Outcome`、`RunView`、`CancelView`、`AuditEvent*`、`CancelSignal`）。
- 端口：`RunPort`（`start/finish/cancel_requested/audit`）。

## 4. 技术栈

- PostgreSQL `LISTEN/NOTIFY`（asyncpg）；断线按 `cancel_requested_at` 补读。
- SQLAlchemy 2.x async；唯一索引 + 条件更新 `WHERE finished_at IS NULL`。
- 脱敏：`shared/observability/redaction.py`。
- 测试：pytest + 临时 schema；并发事务模拟竞态。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/runtime_control/tests
```

- `test_run_terminal_state.py`：并发终结一次成功、超限拒绝、终态不可回退、`TIMEOUT`。
- `test_cancel_notify.py`：丢通知补读、重复取消幂等、审计留痕、脱敏断言。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 3 | 运行记录与四终态、预算字段 |
| 阶段 3 | 取消意图 + `LISTEN/NOTIFY` + 补读 |
| 阶段 3 | 审计与超限；`A-05` 联调 |
| 阶段 3 起 | s06 |

## 7. 验收标准

- s06：点击停止 1 秒内停更（`AC-09.1/09.2`）；超限拒绝并审计；并发终结唯一。
- 重复取消/终结幂等；`TIMEOUT` 可查询。
- 审计可查询且不含凭据、正文、Cookie、完整模型请求体。
- `RunPort` 在 C 的单测中可用 Fake 替换，签名一致。
