# tenancy · 工作区、成员与授权

> 所属：A 域 platform · 负责人 A · 依据 01 §2.1、02 §2.1

## 1. 职责

- 工作区（租户）创建与查询；成员增删与角色变更。
- 三角色：`WORKSPACE_ADMIN`（ADM）/ `CONTRIBUTOR`（CON）/ `KNOWLEDGE_USER`（USE）；每租户内一种固定角色。
- 库级授权 `kb_access.level = READ / WRITE / MANAGE`（`MANAGE ⊇ WRITE ⊇ READ`）。
- 为 `AuthzPort` 提供 `AuthContext` / `AuthorizedScope`。

**不做：** 登录会话（`identity`）、内容侧维护（经 `ContentMaintenance`）。

## 2. 接口规范

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/workspaces` | 已登录 | 仅本人成员关系，`Page<WorkspaceView>` |
| GET | `W` | 成员 | `WorkspaceView{workspace_id,name,role,can_create_kb}`；切租户重算权限 |
| GET | `W/members` | ADM | `Page<MemberView>` |
| POST | `W/members` | ADM | `MemberInput{user_id,role,can_create_kb?}` → 201 |
| PATCH | `W/members/{user_id}` | ADM | `RolePatch`（角色或 `can_create_kb` 至少一项） |
| DELETE | `W/members/{user_id}` | ADM | 解除成员关系并使该租户授权失效 |
| GET | `K/grants` | ADM | `Page<KbGrantView>` |
| PUT | `K/grants/{user_id}` | ADM | `KbGrantInput{level}`；成员与库须同租户 |
| DELETE | `K/grants/{user_id}` | ADM | 撤权后原文与会话证据重新鉴权 |

权限矩阵（01/架构 §9.1）：

| 操作 | ADM | CON | USE |
| --- | --- | --- | --- |
| 登录与切换工作区 | 仅已授权 | 仅已授权 | 仅已授权 |
| 模型配置、成员与角色 | 本租户 | 禁止 | 禁止 |
| 知识库创建/编辑/删除 | 本租户 | 授权范围（需 `MANAGE`） | 禁止 |
| 上传/URL 提交/重试/覆盖/文档删除 | 本租户 | 授权范围（`WRITE`） | 禁止 |
| URL 导入人工确认 | 本租户 | 禁止 | 禁止 |
| 知识库列表与文档状态 | 本租户 | 授权范围 | 仅授权库与已发布文档元数据 |
| 问答/停止生成 | 已选授权库，本人会话 | 同左 | 同左 |
| 引用预览/下载 | 实时二次鉴权 | 同左 | 同左 |
| 运行与异常日志 | 本租户脱敏 | 仅个人任务状态 | 禁止 |

## 3. 依赖

- 表：`workspaces`、`workspace_members`、`kb_access`。
- 契约：`contracts/auth.py`（`AuthContext`、`AuthorizedScope`、`Role`、`GrantLevel`）。
- 跨域：`KnowledgeScopePort.find_active_kbs`（B）校验库有效性；删除经 `ContentMaintenance`。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；`(workspace_id,user_id)` 与 `(workspace_id,kb_id,user_id)` 唯一。
- 授权判定纯函数化，穷举矩阵单测。
- 测试：pytest + 临时 schema + 双租户工厂。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/tenancy/tests
```

- `test_membership.py`：角色变更、同人跨租户不同角色、切换重算、移除后立即失效。
- `test_kb_grants.py`：`READ/WRITE/MANAGE` 包含关系、撤权后读写拒绝、跨租户 403。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 工作区与成员 CRUD |
| 阶段 2 | 三角色与 `AuthzPort` 判定 |
| 阶段 2 | 库级授权与撤权即时生效 |
| 阶段 3 起 | s01 真实接入 |

## 7. 验收标准

- s01 跨租户登录/检索/直读/撤权通过。
- 同人跨租户角色不同；切换后权限重算。
- 撤权在同一请求之后立即生效。
- 直接读取异工作区资源 403（`AC-01.3`），文案不泄露资源详情。
- 角色 × 操作矩阵穷举测试通过。
