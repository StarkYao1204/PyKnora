# migration · WeKnora 迁移

> 所属：B 域 knowledge · 负责人 B

## 1. 职责

- 从 WeKnora 迁移知识库、文档、原件与角色，映射到 PyKnora 的工作区/成员/角色。
- 三阶段：`plan`（只读清单、数量与异常报告）→ `apply`（按资产映射幂等导入）→ `verify`（归属、角色、哈希、数量、引用定位、抽样问答）。
- 未知角色或无法匹配的身份只列入异常清单，人工核验后再授权。

**不做：** 在线双写；P0 为离线迁移。Web 入口使用 PyKnora 自有前端。

## 2. 接口规范

```powershell
uv run python -m pyknora.knowledge.migration plan   --source <dsn> --out dist/migrate/plan.json
uv run python -m pyknora.knowledge.migration apply  --plan dist/migrate/plan.json --target <dsn>
uv run python -m pyknora.knowledge.migration verify --plan dist/migrate/plan.json --target <dsn>
```

输出：`plan.json`（实体计数、字段映射、异常）、`apply-report.json`（成功/跳过/失败）、`verify-report.json`（差异明细）。

幂等键：源端实体 ID + 内容哈希；重跑只补缺失与变更。

## 3. 依赖

- 源端：WeKnora 只读连接（先核实版本、数据库与原件存放位置）。
- 目标：本域 service（不绕过状态机），归档原件后走标准入库。
- 测试资产：`test-fixtures/migration/`。

## 4. 技术栈

- Python CLI；SQLAlchemy Core 读取源端。
- 校验：内容 `sha256`、切片数量、向量维度、角色映射。
- 测试：pytest + 脱敏样本库；不连真实 WeKnora。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/migration/tests
```

- `plan` 计数与差异报告稳定；源版本差异有明确提示。
- `apply` 重跑幂等（第二次全部 skipped）；失败项可单独重试。
- 异常清单：字段缺失、角色未知、原件缺失、哈希不符、重复导入。
- `verify` 能发现人为篡改（归属、角色、数量、哈希）。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D19 | `plan` 与字段/角色映射 |
| D20 | `apply` 幂等导入与归档 |
| D21 | `verify` 与异常清单 |
| D22+ | s08 迁移部分 |

## 7. 验收标准

- s08 迁移部分通过：样本数据 plan/apply/verify 一致，重跑结果不变。
- 迁移后工作区归属、角色映射、原件哈希与数量核对一致。
- 异常清单可定位到源端实体 ID；未知身份不被自动授权。
- 迁移后抽样问答可用（与 C 联调）。
