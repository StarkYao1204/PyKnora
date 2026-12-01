# REST 路径与权限总表

> 依据 `docs/architecture/overview.md` §9.1。所有接口前缀 `/api`；HTTPS；鉴权基于服务端会话 Cookie（`HttpOnly` / `Secure` / `SameSite`）；变更请求需 `X-CSRF-Token`。
> 所有响应用 `contracts/common.py` 的 `ApiResponse` 包装（健康探针除外）。

## 1. 角色

P0 在每个租户内为成员分配**一种固定角色**，知识库授权进一步限定资源范围：

| 角色 | 代号 | 说明 |
| --- | --- | --- |
| 工作区管理员 | `workspace_admin` | 管理本租户成员、模型配置、知识库与文档；确认 URL 导入 |
| 内容贡献者 | `content_contributor` | 在授权知识库内上传、提交 URL、重试、覆盖、删除文档、管理知识库 |
| 知识使用者 | `knowledge_user` | 在授权知识库内问答、停止生成、查看引用 |

同一用户可在不同租户担任不同角色；切换租户时重新计算角色与知识库权限（见 `AuthzPort`）。

## 2. 身份与租户（A）

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| POST | `/auth/login` | 公开 |
| POST | `/auth/logout` | 已登录 |
| GET | `/auth/me` | 已登录 |
| GET | `/workspaces` | 已加入的租户 |
| POST | `/workspaces` | 运维/管理员单独授予 |
| GET/PUT | `/workspaces/{ws_id}` | 成员 / 管理员 |
| GET/POST | `/workspaces/{ws_id}/members` | 管理员 |
| DELETE | `/workspaces/{ws_id}/members/{user_id}` | 管理员 |
| PUT | `/workspaces/{ws_id}/kb-access` | 管理员 |

## 3. 模型配置（A）

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET/POST | `/model-configs` | 管理员 |
| GET | `/model-configs/{id}` | 管理员 |
| POST | `/model-configs/{id}/probe` | 管理员 |
| POST | `/model-configs/{id}/activate` | 管理员（新 Embedding 配置先保存为待启用，迁移后切换） |

## 4. 运行与审计（A）

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/runs`、`/runs/{id}` | 本人运行 / 管理员（本租户脱敏） |
| POST | `/runs/{id}/cancel` | 发起人 / 管理员 |
| GET | `/audit-events` | 管理员（本租户脱敏日志）；贡献者仅个人任务状态 |

## 5. 知识库与文档（B）

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/knowledge-bases` | 管理员（本租户）/ 贡献者（授权范围）/ 知识使用者（仅授权库） |
| POST | `/knowledge-bases` | 管理员；贡献者（授权范围） |
| GET/PUT | `/knowledge-bases/{kb_id}` | 管理员；贡献者（授权范围） |
| DELETE | `/knowledge-bases/{kb_id}` | 管理员；贡献者（授权范围）；非空库需二次确认 |
| POST | `/knowledge-bases/{kb_id}/documents` | 管理员；贡献者（授权范围） |
| GET | `/knowledge-bases/{kb_id}/documents?status=` | 管理员；贡献者（授权范围）；知识使用者（仅已完成文档元数据） |
| GET | `/documents/{doc_id}` | 同上 |
| POST | `/documents/batch` | 同上；按单项返回成功/失败/无权 |
| GET | `/documents/{doc_id}/download` | 实时二次鉴权 |
| PUT | `/documents/{doc_id}/content` | 管理员；贡献者（授权范围）；同名覆盖需确认 |
| POST/GET | `/url-imports` | 管理员 / 贡献者（提交）；管理员确认 |
| POST | `/url-imports/{id}/confirm` | 仅管理员 |

## 6. 问答与引用（C）

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET/POST | `/chat-sessions` | 会话所有者（限已选且授权知识库） |
| POST | `/chat-sessions/{id}/message-streams` | 会话所有者；SSE |
| GET | `/chat-sessions/{id}/messages` | 会话所有者 |
| GET | `/citations/{citation_id}` | 实时二次鉴权（会话归属、引用绑定、租户与知识库权限、文档与版本有效性） |

## 7. 健康探针

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health/live` | 进程存活 |
| GET | `/health/ready` | 依赖就绪（DB/队列） |

## 8. 状态枚举

**文档（用户可见）：** `queued`（排队中）、`parsing`（解析中）、`completed`（已完成）、`failed`（解析失败）。

**运行：** `RUNNING` → `COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT`，终态唯一。

## 9. 通用约定

- 分页：`?cursor=` + 响应 `Page[T]`。
- 上传：单文件 ≤ 30MB；网关请求体限制预留 multipart 开销，应用按实际文件流强制上限。
- 错误：见 `docs/api/errors.md`。
- 幂等：变更请求支持 `Idempotency-Key`；批量操作按单项返回结果。
- 越权：直接读取异工作区资源返回 `403`（`AC-01.3`），文案不泄露资源详情；本租户内不存在的资源返回 `404`。
