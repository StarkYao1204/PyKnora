# s08 · 迁移与评测门禁

> 主要域：B（迁移）+ D（评测/门禁） · 复核：B、D

## 场景目标

验证 WeKnora 迁移的 plan/apply/verify 与离线评测门禁，作为发布候选的七项门槛之一。

## 前置条件

- `test-fixtures/migration/` 脱敏样本库。
- `test-fixtures/eval/` 评测集与标注。
- 评测服务可由 compose 拉起。

## 步骤

1. 对样本库执行 `plan`，检查计数与差异。
2. 执行 `apply`，再执行一次验证幂等。
3. 人为篡改一条数据，执行 `verify` 检查能否发现。
4. 运行离线评测，检查指标与门禁判定。
5. 构造失败场景，检查报告明细。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S08-1 | `plan` 计数、映射、冲突与样本一致 |
| S08-2 | `apply` 重跑幂等（第二次全部 skipped） |
| S08-3 | `verify` 能发现计数/哈希/角色篡改 |
| S08-4 | 评测指标达到门槛，门禁判定正确 |
| S08-5 | 门禁失败时报告给出可定位的失败明细，退出码非零 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s08_migration_eval
```
