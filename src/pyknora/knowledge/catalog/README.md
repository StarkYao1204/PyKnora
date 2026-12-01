# catalog · 知识库

> 所属：B 域 knowledge · 负责人 B

## 1. 职责

- 知识库的创建、查看、编辑、删除。
- 同租户内名称唯一（`(workspace_id, name)`），跨租户可重名。
- 删除协调：非空知识库需二次确认；确认后立即停止列表/检索/预览/下载并挡住在途发布，级联清理完成后才报完成。
- 删除时登记内容侧维护（经 `ContentMaintenance`）。

**不做：** 文档管理（`documents`）、权限判定（A 的 `AuthzPort`）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/knowledge-bases` | 列表（游标分页） |
| `POST` | `/knowledge-bases` | 创建 `{name, description}`；重名 409 `kb_name_conflict` |
| `GET` | `/knowledge-bases/{kb_id}` | 详情（含文档计数） |
| `PUT` | `/knowledge-bases/{kb_id}` | 编辑名称/描述；重名 409 |
| `DELETE` | `/knowledge-bases/{kb_id}` | 非空需二次确认；返回删除任务标识 |

约定：

- 管理员可操作本租户全部知识库；贡献者限授权范围；知识使用者仅可读授权库。
- 直接读取异工作区知识库返回 403（`AC-01.3`）；本租户内不存在返回 404。

## 3. 依赖

- 表：`knowledge_bases`（迁移 `0100–0199`）。
- 端口：`AuthzPort`（A）、`ContentMaintenance`（本域 adapters）。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；唯一约束 + 事务保证并发创建不重名。
- 删除为持久任务（Procrastinate），跨存储清理可重试。
- 测试：pytest + 临时 schema + 双租户工厂。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/catalog/tests
```

- 同租户重名创建/改名 409；跨租户同名允许。
- 非空库删除必须二次确认；未确认不删除。
- 删除后列表/检索/预览/下载立即不可见；内容侧清理登记调用一次且幂等。
- 异工作区访问 403；不存在 404。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D04 | CRUD 与唯一约束 |
| D05 | 授权接入与 403/404 语义 |
| D06 | 删除二次确认、级联登记与幂等 |

## 7. 验收标准

- 重名规则与状态码符合契约；并发创建不产生重复名称。
- 删除期间在途任务无法发布内容；清理完成后才确认删除完成。
- 跨租户不可见且不泄露存在性（403 文案不透露资源详情）。
