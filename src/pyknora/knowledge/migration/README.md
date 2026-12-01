# migration · WeKnora 迁移

> 所属：B 域 knowledge · 负责人 B · 依据 01 §6、02 §3.4

## 1. 职责

- 从 WeKnora 迁移知识库、文档、原件与角色，映射到 PyKnora 的工作区/成员/角色。
- 三阶段：`plan`（只读清单、数量与异常）→ `apply`（按映射幂等导入）→ `verify`（计数、哈希、权限、抽样问答）。
- 未知角色/无法匹配身份只列入异常清单，人工核验后再授权。

**不做：** 在线双写；P0 为离线迁移。Web 入口使用 PyKnora 自有前端。

## 2. 接口规范

```powershell
uv run python -m pyknora.knowledge.migration plan   --source-config <path> --manifest <path>
uv run python -m pyknora.knowledge.migration apply  --manifest <path>
uv run python -m pyknora.knowledge.migration verify --manifest <path>
```

清单（manifest）包含源版本、目标工作区、稳定源 ID 与校验和；`apply` 按映射键幂等写入并走标准入库；`verify` 输出计数、哈希、权限与抽样核对报告。

幂等键：`(source_instance_id, source_entity_type, source_id, workspace_id)`。

## 3. 依赖

- 源端：WeKnora 只读连接（先核实版本、数据库与原件路径）。
- 目标：本域 service（不绕过状态机），归档原件后走标准入库；账号/角色由 A 的受控入口启用。
- 表：`migration_mappings`。
- 测试资产：`test-fixtures/migration/`。

## 4. 技术栈

- Python CLI；SQLAlchemy Core 读取源端。
- 校验：内容 `sha256`、切片数量、向量维度、角色映射。
- 测试：pytest + 脱敏样本库；不连真实 WeKnora。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/migration/tests
```

- `plan` 计数与差异稳定；源版本差异有明确提示。
- `apply` 重跑幂等（第二次全部 skipped）；失败项可单独重试。
- 异常清单：字段缺失、角色未知、原件缺失、哈希不符、重复导入。
- `verify` 能发现篡改（归属、角色、数量、哈希）。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 4 | `plan` 与字段/角色映射 |
| 阶段 4 | `apply` 幂等导入与归档 |
| 阶段 4 | `verify` 与异常清单 |
| 阶段 5 起 | s08 迁移部分 |

## 7. 验收标准

- s08 迁移部分通过：plan/apply/verify 一致，重跑结果不变。
- 迁移后工作区归属、角色映射、原件哈希与数量一致。
- 异常清单可定位到源端实体 ID；未知身份不被自动授权。
- 迁移后抽样问答可用（与 C 联调）。
