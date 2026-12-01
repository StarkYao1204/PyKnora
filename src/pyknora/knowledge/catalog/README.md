# catalog · 知识库

> 所属：B 域 knowledge · 负责人 B · 依据 01 §3、02 §3

## 1. 职责

- 知识库创建、查看、编辑、删除。
- 同租户名称唯一（`normalized_name`），跨租户可重名。
- 删除协调：非空知识库需确认令牌；确认后立即撤销可见性并挡住在途发布，物理清理完成后才报成功。

**不做：** 文档管理（`documents`）、权限判定（`AuthzPort`）。

## 2. 接口规范

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `W/knowledge-bases` | 三角色 | `Page<KbView>` |
| POST | `W/knowledge-bases` | ADM 或有创建权的 CON | `KbInput{name,description?}` → 201；重名 `409 KB_NAME_CONFLICT` |
| GET | `K` | 有 READ | `KbView` |
| PATCH | `K` | ADM/MANAGE | `KbPatch`，至少一项 |
| POST | `K/deletions` | ADM 或 CON/MANAGE | `DeleteKbInput{confirmation_token?}` → 202 `DeletionJobView`；非空未确认 409 |

约定：

- 异工作区资源 403 `FORBIDDEN`；同租户缺失 404 `NOT_FOUND`。
- 贡献者创建知识库时，经 `AuthzPort.grant_creator` 在同事务登记其管理授权。

## 3. 依赖

- 表：`knowledge_bases`（迁移 `0100–0199`）。
- 端口：`AuthzPort`（A）、`ContentMaintenance`（本域）。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；唯一约束 + 事务防并发重名。
- 删除为 `deletion_jobs` 持久任务，可重试。
- 测试：pytest + 临时 schema + 双租户工厂。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/catalog/tests
```

- 同租户重名 409；跨租户同名允许。
- 非空库删除必须确认；令牌失效 `409 CONFIRMATION_STALE`。
- 删除后列表/检索/预览/下载立即不可见；清理完成才成功。
- 异工作区 403；不存在 404。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | CRUD 与唯一约束 |
| 阶段 2 | 授权与 403/404 语义 |
| 阶段 2 | 删除确认、级联登记与幂等 |

## 7. 验收标准

- 重名规则与状态码符合契约；并发创建不重复。
- 删除期间在途任务无法发布；清理完成才确认成功。
- 跨租户不泄露存在性。
