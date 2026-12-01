# ops · 受控运维

> 所属：A 域 platform · 负责人 A · 依据 01 §2.1 末、§5 `ContentMaintenance`、§6

## 1. 职责

- 受控运维入口：初始化账号与租户、启用迁移账号凭据、按保留策略清理工作区。
- 保证初始部署时每个工作区至少一位管理员。
- Embedding 受控迁移：确认待启用配置与 `EmbeddingMigrationPlan`，B/C 对账完整后切换有效配置指针。
- 该入口**不进入公开 REST 表**：通过部署内网、受控 CLI 或运维角色鉴权的独立端点暴露。

**不做：** 日常业务 CRUD；不提供任意 SQL 或批量改写。

## 2. 接口/入口

| 入口 | 说明 |
| --- | --- |
| 建账号 / 建租户 | 受控运维命令或内网端点；指定首位 ADM |
| 工作区清理 | 调 `ContentMaintenance.schedule_workspace_cleanup(ctx, workspace_id, tx)` → `DeletionJobView` |
| 迁移账号启用 | 为存量用户启用本地凭据（由 B 的迁移流程调用） |
| Embedding 迁移 | 创建 `EmbeddingMigrationPlan`，验证有效版本快照后切换 |

约定：每个动作写 `audit_events`；清理遵循保留策略；迁移计划必须绑定 `from_config_id`/`to_config_id` 与 `active_version_snapshot_sha256`。

## 3. 依赖

- 表：复用 `users`、`workspaces`、`audit_events`。
- 端口：`ContentMaintenance`（B）、`ModelConfigPort`（本域）、`IndexWritePort`（C，迁移写入）。
- 任务：`CLEANUP_WORKSPACE`。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；或受控 CLI（`uv run python -m pyknora.platform.ops ...`）。
- 异步清理经 Procrastinate，幂等键 = 目标 + 快照。
- 测试：pytest + 临时 schema + Fake 端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/ops/tests
```

- 权限：非运维/非 ADM 访问拒绝。
- 清理：保留策略生效、重复清理幂等、审计留痕、`ContentMaintenance` 被调用一次。
- Embedding 迁移：迁移未完成不切换；失败沿用旧配置。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 建号/建租户入口与权限 |
| 阶段 3 | 工作区清理与保留策略 |
| 阶段 3 起 | Embedding 受控迁移 |

## 7. 验收标准

- 仅受控身份可调用；所有动作可审计。
- 清理不删除保留期内工作区；重复触发结果一致。
- 新 Embedding 配置仅在对账完整后切换。
- 不提供任意数据改写入口；异常输入返回 400/403。
