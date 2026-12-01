# tenancy · 工作区、成员与授权

> 所属：A 域 platform · 负责人 A

## 1. 职责

- 工作区（租户）创建与查询；成员增删。
- 三角色：`workspace_admin`（工作区管理员）/ `content_contributor`（内容贡献者）/ `knowledge_user`（知识使用者）。P0 每租户内**一种固定角色**。
- 知识库级授权（`kb_access`）进一步限定资源范围。
- 为 `AuthzPort` 提供授权判定依据。

**不做：** 登录会话（`identity`）、内容侧维护（经 `ContentMaintenance` 调 B）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/workspaces` | 当前主体已加入的租户 |
| `POST` | `/workspaces` | 创建工作区（创建者为管理员） |
| `GET/PUT` | `/workspaces/{ws_id}` | 详情/改名 |
| `GET` | `/workspaces/{ws_id}/members` | 成员列表 |
| `POST` | `/workspaces/{ws_id}/members` | 添加成员（角色） |
| `DELETE` | `/workspaces/{ws_id}/members/{user_id}` | 移除成员 |
| `PUT` | `/workspaces/{ws_id}/kb-access` | 设置知识库级授权 |

权限矩阵（`docs/architecture/overview.md` §9.1）：

| 操作 | 工作区管理员 | 内容贡献者 | 知识使用者 |
| --- | --- | --- | --- |
| 登录与切换工作区 | 仅已授权 | 仅已授权 | 仅已授权 |
| 模型配置、成员与角色管理 | 允许，本工作区 | 禁止 | 禁止 |
| 知识库创建、编辑、删除 | 允许，本工作区 | 允许，授权范围内 | 禁止 |
| 上传、URL 提交、重试、覆盖、文档删除 | 允许，本工作区 | 允许，授权范围内 | 禁止 |
| URL 导入人工确认 | 允许，本工作区 | 禁止 | 禁止 |
| 知识库列表与文档状态 | 本工作区 | 授权范围内 | 仅授权库与已完成文档元数据 |
| 问答、停止生成 | 已选授权库，限本人会话 | 同左 | 同左 |
| 查看引用、预览、下载 | 实时二次鉴权 | 实时二次鉴权 | 实时二次鉴权 |
| 运行与异常日志 | 本工作区脱敏日志 | 仅个人任务状态 | 禁止 |

## 3. 依赖

- 表：`workspaces`、`workspace_members`、`kb_access`。
- 契约：`contracts/auth.py`（`AuthContext`、`AuthorizedScope`）。
- 跨域：删除知识库时经 `ContentMaintenance`（B）登记内容侧维护。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；`(workspace_id, user_id)` 与 `(workspace_id, name)` 唯一。
- 授权判定以纯函数实现，便于穷举矩阵单测。
- 测试：pytest + 临时 schema + 双租户工厂。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/tenancy/tests
```

- `test_membership.py`：角色变更、同一用户跨租户角色不同、切换租户重新授权、移除成员后立即失效。
- `test_kb_grants.py`：库级授权增删、撤权后读/写均拒绝、贡献者不可越界到未授权库。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D04 | 工作区与成员 CRUD |
| D05 | 三角色矩阵与 `AuthzPort` 判定 |
| D06 | 知识库级授权与撤权即时生效 |
| D12+ | s01 跨租户场景真实接入 |

## 7. 验收标准

- s01 跨租户登录/检索/直读/撤权全部通过。
- 同一用户跨租户角色不同，切换后权限重新计算。
- 撤权在同一请求之后立即生效（无需重新登录）。
- 直接读取异工作区资源返回 403（`AC-01.3`），文案不泄露资源详情。
- 角色矩阵穷举测试覆盖所有（操作 × 角色）。
