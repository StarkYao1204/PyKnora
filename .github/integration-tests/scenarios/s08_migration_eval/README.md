# s08 · 迁移与评测门禁

> 主要域：B（迁移）+ D（评测） · 复核：B、D

## 目标

验证 WeKnora `plan/apply/verify` 与离线评测门禁，作为发布候选门槛之一。

## 前置

- `test-fixtures/migration/` 脱敏样本；`test-fixtures/eval/` 评测集。
- 评测服务可由 compose 拉起。

## 步骤

1. `python -m pyknora.knowledge.migration plan --source-config <path> --manifest <path>`，检查计数与异常。
2. `apply --manifest <path>`，再执行一次验证幂等。
3. 篡改一条数据，`verify --manifest <path>` 检查能否发现。
4. `python -m pyknora.quality.eval run --suite <path> --base-url <url> --out <path>`。
5. 构造失败用例，检查 `EvalReport` 明细与退出码。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S08-1 | `plan` 源版本、目标工作区、稳定源 ID 与校验和完整 |
| S08-2 | `apply` 重跑幂等（第二次全部 skipped）；映射键唯一 |
| S08-3 | `verify` 能发现计数/哈希/角色/归属篡改 |
| S08-4 | `EvalReport.metrics` 含七项门槛，`passed` 正确 |
| S08-5 | 门禁失败时 `case_results` 可定位到 `case_id`，退出码非零 |
| S08-6 | 报告记录数据、模型配置、质量规则、索引与部署版本 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s08_migration_eval
```
