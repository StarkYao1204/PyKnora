# s06 · 取消、限额与审计

> 主要域：A（运行控制）+ C（流式） · 复核：A、C

## 目标

验证取消传播（`AC-09.1/09.2`）、超限、唯一终态与审计脱敏。

## 前置

- 可配置预算：输入/历史/证据 Token、图步数、节点调用、总时长。
- `mocks/deepseek` 可注入慢速分片与中途断开。

## 步骤

1. 发起长问答，收到 `run.started` 后 `POST S/runs/{run_id}/cancellation`。
2. 直接断开 SSE 连接。
3. 触发限额（步数/Token/时长）。
4. 构造超时，确认 `TIMEOUT`。
5. 并发完成 vs 取消同一运行。
6. 查询 `W/runs/{run_id}` 与 `W/audit-events`。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S06-1 | 点击停止后 1 秒内停止新增；已输出保留；`run.finished{status: CANCELLED}`；后台生成终止 |
| S06-2 | 断开连接按取消收尾，仍落唯一终态 |
| S06-3 | 超限拒绝并审计；错误可解释 |
| S06-4 | 完成/取消/超时竞态只有一次终结；重复取消幂等（200 当前 `CancelView`） |
| S06-5 | `TIMEOUT` 终态可查询；`run.finished` 不允许 `RUNNING` |
| S06-6 | 审计字段白名单生效，不含正文/凭据/API Key/Cookie/完整模型请求体 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s06_cancel_limits_audit
```
