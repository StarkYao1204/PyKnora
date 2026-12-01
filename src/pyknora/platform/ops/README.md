# ops · 受控运维

> 所属：A 域 platform · 负责人 A

## 1. 职责

- 受控运维动作：建号、建租户、工作区清理、保留策略执行。
- Embedding 配置受控迁移：在租户已有向量数据时，由运维执行重算/回填后切换启用版本（配合 `model_config`）。
- 每个动作有明确权限与审计留痕；只做"最小必要"操作。

**不做：** 日常业务 CRUD；不提供任意 SQL 或批量改写能力。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/ops/users` | 创建账号（仅运维角色） |
| `POST` | `/ops/workspaces` | 创建租户并指定管理员 |
| `POST` | `/ops/workspaces/{id}/cleanup` | 触发工作区清理（软删 + 异步回收） |
| `POST` | `/ops/workspaces/{id}/embedding-migration` | 受控切换 Embedding 配置 |
| `GET` | `/ops/jobs/{id}` | 运维任务状态 |

约定：运维端点校验运维角色；所有动作写 `execution_audits`；清理遵循保留策略，不可绕过。

## 3. 依赖

- 表：复用 `users`、`workspaces`、`execution_audits`。
- 端口：`ContentMaintenance`（B）用于内容侧回收登记；`ModelConfigPort`（A）取待启用配置。
- 任务：`platform.cleanup_workspace`。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async。
- 异步清理与迁移通过 Procrastinate，幂等键 = `workspace_id + epoch` / `workspace_id + config_version`。
- 测试：pytest + 临时 schema + Fake 任务端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/ops/tests
```

- 权限：非运维角色访问 403。
- 清理：保留策略生效、重复清理幂等、审计留痕、内容侧维护被调用。
- Embedding 迁移：迁移完成前不切换；失败可回滚到旧配置。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D11 | 建号/建租户端点与权限 |
| D12 | 清理任务与保留策略 |
| D12+ | Embedding 受控迁移与运维审计 |

## 7. 验收标准

- 仅运维角色可调用；所有动作可审计。
- 清理不删除仍在保留期内的工作区；重复触发结果一致。
- 新 Embedding 配置仅在迁移完成后切换，切换前旧配置继续服务。
- 不提供任意数据改写入口；异常输入返回 400/403。
