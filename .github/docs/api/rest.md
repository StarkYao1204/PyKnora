# REST 路径与权限总表

> **唯一依据：** `并行开发规范/01-统一接口契约.md`（契约 p0.1）与 `02-统一数据与字段规范.md`。
> 本文只做索引；字段、状态码、错误码以 01/02 为准。
> 基础路径 `/api/v1`。`W` = `/workspaces/{workspace_id}`，`K` = `W/knowledge-bases/{kb_id}`，`S` = `W/chat-sessions/{session_id}`；路径参数为 UUID。

## 1. 通用规则

- **成功包络**：`{"data": ..., "request_id": "<uuid>"}`；列表 `data` 为 `Page<T>`；二进制流与 SSE 使用原生响应，响应头带 `X-Request-ID`。
- **错误包络**：`{"error": {"code", "message", "retryable", "details"?}, "request_id"}`。
- **状态码**：`201` 新建，`202` 已登记（异步，查任务详情），`204` 无内容（如有）。
- **会话 Cookie**：`__Host-pyknora_session`，`HttpOnly; Secure; SameSite=Lax; Path=/`。
- **CSRF**：变更请求（含登录与 POST SSE）带 `X-CSRF-Token`；先 `GET /auth/csrf`；登录成功后轮换。
- **分页**：`limit` 默认 20、最大 100；`cursor` 为与租户及筛选绑定的不透明值；按创建时间与 UUID 稳定降序（消息按会话序号升序）。
- **幂等**：上传、批量重试/删除、URL 提交/确认、版本启用、问答提交带 `Idempotency-Key`；同键不同参 `409 IDEMPOTENCY_CONFLICT`；重复问答流 `409 STREAM_ALREADY_EXISTS` 并返回已有 `run_id`。
- **越权**：对象属于其他租户 → `403 FORBIDDEN`（统一文案）；同租户缺失 → `404 NOT_FOUND`；已知引用指向失效版本 → `410 VERSION_UNAVAILABLE`（先判权）。
- **文件上限**：30,000,000 字节；网关为 multipart 预留开销，后端按实际字节校验。

## 2. 角色与授权

| 简称 | 枚举 | 说明 |
| --- | --- | --- |
| ADM | `WORKSPACE_ADMIN` | 管理本租户成员、模型配置、知识库与文档、URL 确认、审计 |
| CON | `CONTRIBUTOR` | 在授权知识库内创建/管理、上传、重试、覆盖、删除、提交 URL |
| USE | `KNOWLEDGE_USER` | 授权知识库内问答、停止生成、查看引用；仅见已发布文档元数据 |

`GrantLevel = READ / WRITE / MANAGE`，包含关系 `MANAGE ⊇ WRITE ⊇ READ`。同租户成员可在不同工作区拥有不同角色。

## 3. 健康与身份（A）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/health/live`、`/health/ready` | 公开 | `HealthView{status: OK / NOT_READY}`；ready 依赖数据库与迁移，未就绪 `503` |
| GET | `/auth/csrf` | 公开 | `CsrfView{csrf_token}`；登录前获取，登录后轮换 |
| POST | `/auth/login` | 公开 + CSRF | `LoginInput{username,password}` → `SessionView`，设置会话 Cookie |
| POST | `/auth/logout` | 已登录 | `Ack{ok}`；注销服务端会话并清 Cookie |
| GET | `/auth/me` | 已登录 | `UserView` |
| GET | `/workspaces` | 已登录 | `Page<WorkspaceView>`，仅本人成员关系 |
| GET | `W` | 工作区成员 | `WorkspaceView`；切租户时调用，服务端按该路由重算权限 |

## 4. 成员与库授权（A）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `W/members` | ADM | `Page<MemberView>` |
| POST | `W/members` | ADM | `MemberInput` → 201 `MemberView` |
| PATCH | `W/members/{user_id}` | ADM | `RolePatch` → 200 `MemberView`；立即生效 |
| DELETE | `W/members/{user_id}` | ADM | `Ack`；解除成员关系并使该租户授权失效 |
| GET | `K/grants` | ADM | `Page<KbGrantView>` |
| PUT | `K/grants/{user_id}` | ADM | `KbGrantInput{level}` → `KbGrantView`；成员与库须同租户 |
| DELETE | `K/grants/{user_id}` | ADM | `Ack`；撤权后原文与会话证据重新鉴权 |

## 5. 模型配置与运行（A）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `W/model-configs` | ADM | `ModelConfigSlotsView`，按 CHAT/EMBEDDING/RERANK 返回生效版本 |
| GET/POST | `W/model-configs/{model_type}/versions` | ADM | GET `Page<ModelConfigView>`；POST `ModelConfigInput` → 201 新草稿 |
| GET/DELETE | `W/model-configs/{model_type}/versions/{model_config_id}` | ADM | GET `ModelConfigView`；DELETE `Ack`（引用中/生效中不可撤销） |
| POST | `W/model-configs/{model_type}/versions/{model_config_id}/probe` | ADM | `ProbeResult`；绑定当前配置指纹 |
| POST | `W/model-configs/{model_type}/versions/{model_config_id}/activation` | ADM | `ModelConfigView`；探测成功才可启用；已有向量先走受控迁移 |
| GET | `W/runs/{run_id}` | ADM 或本人发起者 | `RunView`；ADM 见本租户脱敏元数据 |
| GET | `W/audit-events` | ADM | 分页，按 `run_id`/`action`/`from_at`/`to_at` 筛选 |
| POST | `S/runs/{run_id}/cancellation` | 会话本人 | RUNNING → 202 `CancelView`；已终态 → 200 当前 `CancelView` |

## 6. 知识库与文档（B）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET/POST | `W/knowledge-bases` | GET 三角色；POST ADM/有创建权的 CON | GET `Page<KbView>`；POST `KbInput` → 201 `KbView`；同租户名称唯一 |
| GET/PATCH | `K` | GET 有 READ；PATCH ADM/MANAGE | `KbView` |
| POST | `K/deletions` | ADM 或 CON/MANAGE | `DeleteKbInput` → 202 `DeletionJobView`；非空未确认 409 + 确认令牌 |
| GET | `K/documents` | ADM 或有 READ | 分页，可按 `status` 筛选；USE 仅见已发布文档元数据 |
| GET | `K/documents/{document_id}` | ADM 或有 READ | `DocumentView`；覆盖失败时可同时返回有效旧版与最新失败状态 |
| POST | `K/uploads` | ADM 或 CON/WRITE | multipart `file` + 可选 `overwrite_token` → 202 `UploadAccepted`；同名冲突 409 + 令牌 |
| GET | `K/documents/{document_id}/versions/{version_id}/source` | 有 READ | 受控文件流；校验生效版本与权限；HTML 仅下载或安全净化预览 |
| POST | `K/document-retry-batches` | ADM 或 CON/WRITE | `BatchDocumentsInput` → 202 `BatchResult`；逐项结果 |
| POST | `K/document-deletion-batches` | ADM 或 CON/WRITE | 202 `BatchResult`；立即撤销可见性并登记清理 |
| GET | `W/ingestion-jobs/{job_id}` | ADM 或有权限的原发起者 | `IngestionJobView`（阶段、尝试、脱敏失败原因） |
| GET | `W/deletion-jobs/{job_id}` | ADM 或有权限的原发起者 | `DeletionJobView`；物理清理完成才报成功 |
| GET/POST | `K/url-imports` | ADM 或 CON/WRITE | GET 分页且可按 `status`；POST `UrlImportInput` → 201 待确认 |
| GET | `K/url-imports/{url_import_id}` | ADM 或有权限的原发起者 | `UrlImportView`（含去重/版本结果） |
| POST | `K/url-imports/{url_import_id}/confirmation` | ADM | `UrlConfirmInput` → 202 `UrlImportView`；登记确认人/依据并入队 |

## 7. 会话、问答与引用（C）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET/POST | `W/chat-sessions` | 已授权的 ADM/CON/USE | GET `Page<ChatSessionView>`；POST `ChatSessionInput` → 201；仅本人会话 |
| GET | `S` | 会话本人 | `ChatSessionView` |
| GET | `S/messages` | 会话本人 | `Page<ChatMessageView>`；逐条复核证据授权，失效项隐藏受限正文 |
| POST | `S/message-streams` | 会话本人 | `ChatQuestionInput`，`Accept: text/event-stream`；任一所选库越权，开流前 403 |
| GET | `S/citations/{citation_id}` | 会话本人且仍有当前来源 READ | `CitationPreview`；实时二次鉴权 |

外链与详情见 `docs/api/sse.md`、`docs/api/errors.md`。
