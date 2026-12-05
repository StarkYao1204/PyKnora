# 接口全流程

从登录走到流式问答，再到引用核验与索引运维。示例使用 PowerShell 的 `curl.exe` 与浏览器 `fetch`，`HOST` 代表服务地址。

## 0. 约定

- **基础路径** `/api/v1`。除 SSE 外均为 JSON。
- **两种返回形状**：管理类接口（登录、工作区、成员、模型配置、审计、运行记录）返回包络 `{data, request_id}`；业务接口（知识库、文档、上传、任务、检索、问答、索引运维）直接返回数据对象。
- **会话**：登录后下发 HttpOnly Cookie，后续请求都要带 Cookie（`fetch` 用 `credentials: "include"`）。
- **CSRF**：所有会改动数据的请求（POST / PUT / PATCH / DELETE，含问答）必须带请求头 `X-CSRF-Token`，值取自 `GET /auth/csrf`。登录与建管理员成功后令牌会轮换，响应里会给出新值。
- **请求 ID**：响应头 `X-Request-ID` 与包络里的 `request_id` 一致，排查问题时带上它。
- **路径里的 `{w}`** 指 `workspace_id`，登录后从 `GET /workspaces` 取得。

```powershell
$base = "http://HOST/api/v1"
# 1. 取 CSRF（同时写入 Cookie 罐）
$csrf = (curl.exe -s -c cookies.txt "$base/auth/csrf" | ConvertFrom-Json).data.csrf_token
# 2. 登录；响应里的 csrf_token 是轮换后的新令牌
$r = curl.exe -s -b cookies.txt -c cookies.txt -H "Content-Type: application/json" `
  -H "X-CSRF-Token: $csrf" -d '{"username":"admin","password":"<口令>"}' "$base/auth/login" | ConvertFrom-Json
$csrf = $r.data.csrf_token
$w = (curl.exe -s -b cookies.txt "$base/workspaces" | ConvertFrom-Json).data.items[0].workspace_id
```

## 1. 账号

| 接口 | 说明 |
| --- | --- |
| `GET /auth/csrf` | 取 CSRF 令牌，同时下发 Cookie |
| `POST /auth/login` | `{username, password}` → `{user, expires_at, csrf_token}` |
| `POST /auth/register` | 自助注册，账号为 `PENDING`，等管理员审核；被拒绝过的可重新提交 |
| `POST /auth/register-admin` | `{username, password, workspace_name, admin_code}`：凭部署验证码新建工作区并成为管理员，直接登录 |
| `GET /auth/me` | 当前账号 |
| `POST /auth/logout` | 注销服务端会话 |
| `POST /auth/change-password` | `{current_password, new_password}`；其它会话立即失效 |

- 口令策略：15–64 个字符。用户名 3–64 个字符，字母、数字、下划线、点、横线或中文，入库前去空白并转小写。
- 登录失败：口令错误 `401 INVALID_CREDENTIALS`；账号待审核 / 被拒绝 / 被停用 `403 ACCOUNT_PENDING` / `ACCOUNT_REJECTED` / `ACCOUNT_DISABLED`（仅口令正确时才区分）。
- 连续失败触发限流：`429 RATE_LIMITED`，`details.retry_after_ms` 给出等待毫秒数。注册接口同样按来源地址限流。

## 2. 工作区与成员

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /workspaces` | 登录 | 我加入的工作区（分页），后续请求都带 `workspace_id` |
| `GET /workspaces/{w}` | 登录 | 工作区详情 |
| `GET /workspaces/{w}/members` | 管理员 | 成员列表（分页） |
| `POST /workspaces/{w}/members/create-user` | 管理员 | `{username, password, display_name?, role}`：直接建号并加入本工作区 |
| `PATCH /workspaces/{w}/members/{user_id}` | 管理员 | `{role}`：改角色 |
| `PUT /workspaces/{w}/members/{user_id}/access` | 管理员 | `{enabled}`：启用 / 停用，停用立即失去访问权 |
| `DELETE /workspaces/{w}/members/{user_id}` | 管理员 | 移除成员，等价于停用 |
| `POST /workspaces/{w}/members/{user_id}/reset-password` | 管理员 | `{new_password}`；该账号全部会话立即失效 |
| `GET /workspaces/{w}/registrations?status=PENDING` | 管理员 | 按状态列账号，默认待审核 |
| `POST /workspaces/{w}/registrations/{user_id}/approve` | 管理员 | 通过审核，账号加入本工作区 |
| `POST /workspaces/{w}/registrations/{user_id}/reject` | 管理员 | `{reason}`：拒绝 |

工作区必须始终保留至少一位启用的管理员，否则相关操作返回 `409 INVALID_STATE`。

## 3. 模型配置

工作区至少要有可用的 **Chat** 与 **Embedding** 配置；Rerank 可选（缺失时走纯 RRF）；Vision 用于扫描页识别的最后一档。配置可由环境变量提供，也可在这里创建版本、探测后启用。

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /workspaces/{w}/model-configs` | 管理员 | 各类型当前生效的配置 |
| `GET /workspaces/{w}/model-configs/effective` | 管理员 | 每个类型实际生效的配置及来源（环境变量 / 库） |
| `GET /workspaces/{w}/model-configs/readiness` | 登录 | Chat / Embedding / Rerank 是否可用 |
| `GET`、`POST /workspaces/{w}/model-configs/{model_type}/versions` | 管理员 | 列出 / 新建配置版本，`model_type` 为 `CHAT` / `EMBEDDING` / `RERANK` / `VISION` |
| `GET`、`DELETE .../versions/{model_config_id}` | 管理员 | 查看 / 删除（生效中的不能删） |
| `POST .../versions/{model_config_id}/probe` | 管理员 | 连通性探测；Embedding 会探测出向量维度 |
| `POST .../versions/{model_config_id}/activation` | 管理员 | 启用；未探测成功返回 `409 MODEL_PROBE_REQUIRED` |
| `GET /workspaces/{w}/model-configs/CHAT/options` | 登录 | 可选的 Chat 模型列表 |
| `POST /workspaces/{w}/model-configs/CHAT/switch/{model_config_id}` | 管理员 | 切换工作区的 Chat 模型 |
| `POST /workspaces/{w}/model-configs/EMBEDDING/{model_config_id}/switch` | 管理员 | `{kb_id, settings?}`：对指定知识库发起全量重建并切换 Embedding |

新建版本的请求体：

```json
{"provider":"openai_compatible","endpoint":"https://.../v1","model_name":"...","api_key":"...","timeout_ms":60000}
```

- `provider` 取 `openai_compatible`（任何 OpenAI 兼容接口）、`deepseek` 或 `mock`（离线替身）；Rerank 另支持 `dashscope`、`cohere`、`jina`。
- API Key 加密落库，之后只返回掩码。
- 知识库已有索引时不能直接启用另一个 Embedding 配置（`409 MODEL_MIGRATION_REQUIRED`），必须走「重建并切换」或 Embedding 迁移，见第 9 节。

## 4. 知识库与文档

每个成员至多一个**个人知识库**；建库、改库、删库仅管理员，普通用户只能使用自己的库。

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /workspaces/{w}/knowledge-bases` | 登录 | 管理员看到工作区全部库（带归属人），普通用户只看到自己的 |
| `POST /workspaces/{w}/knowledge-bases` | 管理员 | `{name, description?, owner_user_id?}` 建库；归属人必须是本工作区启用的成员，默认是自己 |
| `POST /workspaces/{w}/knowledge-bases/personal` | 登录 | 确保自己的个人库存在（没有则创建），返回 `{kb_id, name, created}` |
| `GET`、`PATCH /workspaces/{w}/knowledge-bases/{kb_id}` | 登录 / 管理员 | 详情 / 改名与描述 |
| `DELETE /workspaces/{w}/knowledge-bases/{kb_id}?confirm=true` | 管理员 | 删库；库非空时必须带 `confirm=true`，否则 `409 CONFIRMATION_REQUIRED` |
| `GET .../knowledge-bases/{kb_id}/documents` | 登录 | 库内未删除文档；普通用户只看到自己的 |
| `GET`、`DELETE .../documents/{document_id}` | 登录 | 文档详情 / 软删除（只能删自己的，管理员可删任何文档） |
| `GET .../documents/{document_id}/versions` | 登录 | 版本列表，`is_active` 标出当前生效版本 |

- 同一成员已有个人库时再建返回 `409`。
- 访问他人的库或文档一律 `404`，不区分「不存在」与「无权」。
- 删除立即让文档从列表、检索与引用中消失；存储由后台任务回收。

## 5. 上传

```powershell
curl.exe -s -b cookies.txt -c cookies.txt -H "X-CSRF-Token: $csrf" `
  -F "file=@差旅制度.txt;type=text/plain" "$base/workspaces/$w/knowledge-bases/$kb/documents/upload"
```

| 接口 | 说明 |
| --- | --- |
| `POST /workspaces/{w}/knowledge-bases/{kb_id}/documents/upload` | 上传到指定知识库；可带 `document_id` 表示为该文档上传新版本 |
| `POST /workspaces/{w}/documents/upload` | 上传到自己的个人库（没有则自动创建） |

multipart 字段：`file`（必填）、`document_id`（可选）。

响应 `UploadAcceptedResponse`：

```json
{"job_id":"...","verdict":"NEW","document_id":"...","version_id":"...",
 "content_sha256":"64 位十六进制","job_status":"QUEUED","version_no":1,"is_new_version":true}
```

| 情况 | 状态码 | 说明 |
| --- | --- | --- |
| 新内容 | `201` | `job_status=QUEUED`，凭 `job_id` 轮询 |
| 与生效版本相同 | `200` | `verdict=UNCHANGED`、`job_status=SKIPPED`、`job_id=null` |
| 与历史版本相同 | `200` | 同上，并在 `note` 里说明不会切换生效版本 |
| 该版本正在入库 | `200` | 返回原有 `job_id`，不重复排队 |
| 文件过大 | `413 FILE_TOO_LARGE` | 默认上限 30 MB |
| 类型不支持 | `415 UNSUPPORTED_FILE_TYPE` | 含 `.doc` |
| 工作区没有 Embedding 配置 | `404` | 在登记任何数据之前拒绝 |
| 队列不可用 | `503 QUEUE_UNAVAILABLE` | 可重试 |

- 支持的后缀：`.txt` `.md` `.pdf` `.docx` `.html` `.htm`，以及图片 `.png` `.jpg` `.jpeg` `.bmp` `.tif` `.tiff` `.webp`。
- 文件名作为文档标题，最长 255 个字符。
- `verdict` 为 `NEW` / `CHANGED` / `UNCHANGED`。

## 6. 任务查询与重试

`GET /workspaces/{w}/ingestion-jobs/{job_id}` → `JobStatusView`：

```json
{"job_id":"...","status":"RUNNING","stage":"EMBED","attempt_no":1,
 "failure_reason":null,"error_class":null,"will_retry":false,"next_retry_at":null}
```

- `status`：`QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED`；等待自动重试时仍是 `QUEUED`，由 `will_retry` 与 `next_retry_at` 说明。
- `stage`：`FETCH / PARSE / OCR / OCR_REVIEW / VISION / VISION_REVIEW / CHUNK / EMBED / INDEX / PUBLISH / DONE`，仅运行中有值。
- `error_class`：`TRANSIENT / PERMANENT / STUCK / TIMEOUT / QUEUE_UNAVAILABLE`。
- `failure_reason`：失败时是原因；**成功时如果解析有提示**（例如 PDF 有若干页没有可提取的文字），也会放在这里，前端应原样展示。
- 普通用户只能看到自己发起的任务。

`POST .../ingestion-jobs/{job_id}/retry`：把失败的任务重新排队（`202`）。任务不是失败状态返回 `409`；索引迁移与重建任务不走这个入口，而是在「检索与索引」页重新发起。

## 7. 检索

`POST /workspaces/{w}/retrieval/search`（只读查询，不需要 CSRF）：

```json
{"query":"住宿费上限","kb_ids":["..."],"mode":"hybrid","top_k":5}
```

- `mode`：`hybrid`（默认）或 `vector`；`top_k`、`min_score`、`rrf_min_score` 可选，不传就用工作区保存的检索参数。
- 响应：`{"query","total","items":[{"ref","text","locator","title","score","rank"}],"retrieval":{...}}`。
- `retrieval.mode` 为 `RERANK` 或 `RRF_ONLY`；降级时 `degraded_reason` 说明原因（`NOT_CONFIGURED` / `TIMEOUT` / `ERROR` 等）。
- 普通用户只会命中自己上传的文档；访问他人的库返回 `404`。

## 8. 问答

`POST /workspaces/{w}/qa/ask`（需要 CSRF）：

```json
{"query":"住宿费上限是多少","kb_ids":["..."],"stream":true}
```

- 新会话必须带 `kb_ids`；带 `conversation_id` 则沿用该会话绑定的知识库，此时 `kb_ids` 可省略。
- 可选 `top_k`、`mode` 覆盖工作区参数。
- 浏览器 `EventSource` 不支持 POST，用 `fetch` 读取流：

```ts
const resp = await fetch(`/api/v1/workspaces/${w}/qa/ask`, {
  method: "POST",
  credentials: "include",
  headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
  body: JSON.stringify({ query, kb_ids, stream: true }),
});
const reader = resp.body!.getReader();
const decoder = new TextDecoder();
let buffer = "";
for (;;) {
  const { done, value } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });
  // 按 "\n\n" 切帧，每帧含 id / event / data 三行
}
```

事件顺序（终态恰好一次）：

| 事件 | data |
| --- | --- |
| `meta` | `{"run_id","conversation_id","message_id","budget":{"deadline_at","max_output_tokens"}}` |
| `stage` | `{"stage":"RETRIEVING | GENERATING | VALIDATING","message"}` |
| `delta` | `{"text":"增量片段"}`（多次） |
| `citations` | `{"items":[{ref,locator,title,rank,quote_hash}]}`，**不含正文** |
| `done` | `{"run_id","status","answer_kind","answer","refusal_code","usage"}` |
| `error` | `{"run_id","error":{"code","message"}}` |

- `done.status`：`COMPLETED / CANCELLED / TIMEOUT`；`answer_kind`：`ANSWER / REFUSAL / PARTIAL / NONE`。
- 没有证据：固定拒答文案，`answer_kind=NONE`，`refusal_code` 为 `NO_EVIDENCE`（没有召回候选）或 `INSUFFICIENT_EVIDENCE`（有候选但没有可用证据）。
- 回答没有任何引用或引用全部失效：`REFUSAL`，`refusal_code` 为 `NO_CITATION` 或 `CITATIONS_INVALID`。
- 依赖服务故障：发出 `error` 事件，`message` 是固定文案，内部细节只进服务端日志。
- **取消**：记住 `meta.run_id`，调 `POST /workspaces/{w}/qa/runs/{run_id}/cancel`；客户端断开不等于后端取消。

同步模式（`stream:false`，默认）消费同一条事件流，返回：

```json
{"query":"...","answer":"...","answer_kind":"ANSWER","grounded":true,"status":"COMPLETED",
 "run_id":"...","conversation_id":"...","message_id":"...","citations":[...],"usage":{...}}
```

### 会话历史

| 接口 | 说明 |
| --- | --- |
| `GET /workspaces/{w}/qa/conversations?limit=&cursor=` | 自己的会话列表（最近更新在前） |
| `POST /workspaces/{w}/qa/conversations` | `{kb_ids}`：只创建会话 |
| `PATCH /workspaces/{w}/qa/conversations/{conversation_id}` | `{title}`：重命名 |
| `DELETE /workspaces/{w}/qa/conversations/{conversation_id}` | 软删除会话 |
| `GET .../conversations/{conversation_id}/messages?limit=&before=` | 消息分页（升序返回，`before` 为更早一页的游标） |
| `GET /workspaces/{w}/qa/runs/{run_id}` | 运行的最终状态与回答（断线后可追溯） |

会话按用户隔离，管理员也看不到别人的会话。

## 9. 引用原文与索引运维

**引用原文**：`POST /workspaces/{w}/retrieval/excerpts`，请求体是一条引用的 `ref`：

```json
{"workspace_id":"...","kb_id":"...","document_id":"...","version_id":"...","chunk_id":"..."}
```

返回 `{ref, title, locator, text, highlight_ranges, quote_hash}`。读取时实时二次鉴权：文档已删除、版本已被替换返回 `410 VERSION_UNAVAILABLE`；带 `?quote_hash=` 时内容不一致也返回 `410`。

**检索参数**：`GET` / `PUT /workspaces/{w}/retrieval/settings`（`PUT` 需管理员）：

```json
{"query":{"top_k":10,"candidate_pool":30,"rrf_k":60,"vector_weight":1,"keyword_weight":1,
          "min_score":0,"rrf_min_score":0,"rerank_enabled":true,"rerank_top_n":20,
          "rerank_relative_floor":0,"default_mode":"hybrid","query_rewrite_enabled":false},
 "index":{"chunk_size":400,"chunk_overlap":0,"max_chars":800,"preprocessing_version":"v1",
          "embedding_config_id":null}}
```

- `query` 保存即生效；`index` 需要发起全量重建才生效，响应里的 `rebuild_required` 指出是否与当前索引不一致。

**索引代次**（均需管理员，`init-g1` 除外）：

| 接口 | 说明 |
| --- | --- |
| `GET .../retrieval/knowledge-bases/{kb_id}/generations` | 知识库的全部代次及状态 |
| `POST .../retrieval/knowledge-bases/{kb_id}/generations/init-g1` | 初始化默认代次（首次上传时也会自动创建） |
| `POST .../retrieval/knowledge-bases/{kb_id}/generations/build` | 按给定的配置指纹创建候选代次 |
| `POST .../retrieval/generations/{generation_id}/validate` | 四项校验：数量、隔离、引用完整性、样本检索 |
| `POST .../retrieval/generations/{generation_id}/activate` | 校验通过后原子激活；Embedding 配置随代次同事务切换 |
| `POST .../retrieval/generations/{generation_id}/rollback` | `{reason}`：回滚到曾生效的代次 |

**换 Embedding 配置（迁移）**：

| 接口 | 说明 |
| --- | --- |
| `POST .../retrieval/knowledge-bases/{kb_id}/embedding-migrations` | `{to_config_id}`：发起迁移，返回计划与进度 |
| `GET .../retrieval/embedding-migrations/{plan_id}` | 查询进度：`RUNNING` → `READY`（重建完成，**待激活**）或 `FAILED` |

迁移到 `READY` 后，对候选代次（响应里的 `to_generation_id`）执行校验与激活才会生效。同一目标再次发起即补跑，用来补齐迁移期间新上传的文档。

**切片参数变化（全量重建）**：

| 接口 | 说明 |
| --- | --- |
| `POST /workspaces/{w}/retrieval/index-rebuilds` | `{kb_id, settings?}`：按新的索引期参数重建，`settings` 省略时用已保存的值 |
| `GET .../retrieval/index-rebuilds/{plan_id}` | 进度；`READY` 表示已完成并自动切换 |

Embedding 配置是工作区级的：为一个知识库切换后，其它知识库要各自迁移后才能恢复上传与检索。

## 10. 运行与审计

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /workspaces/{w}/runs/{run_id}` | 本人或管理员 | 运行记录：状态、起止时间、失败原因 |
| `GET /workspaces/{w}/audit-events?limit=&cursor=&run_id=&action=&from_at=&to_at=` | 管理员 | 审计事件分页；时间区间起始包含、结束不包含 |
| `GET /health/live`、`GET /health/ready` | 公开 | 存活 / 就绪（就绪要求数据库可连且已执行迁移） |

## 11. 错误

统一错误包络：`{"error":{"code","message","retryable","details"},"request_id":"..."}`，参数校验失败时附带 `field_errors`。

| 状态码 | 错误码 |
| --- | --- |
| 400 | `INVALID_REQUEST`、`INVALID_CURSOR` |
| 401 | `SESSION_REQUIRED`、`INVALID_CREDENTIALS` |
| 403 | `FORBIDDEN`、`CSRF_INVALID`、`ACCOUNT_PENDING`、`ACCOUNT_REJECTED`、`ACCOUNT_DISABLED`、`ADMIN_CODE_INVALID` |
| 404 | `NOT_FOUND` |
| 409 | `INVALID_STATE`、`USERNAME_TAKEN`、`KB_NAME_CONFLICT`、`DOC_TITLE_CONFLICT`、`VERSION_DUPLICATE`、`CONFIRMATION_REQUIRED`、`MODEL_PROBE_REQUIRED`、`MODEL_MIGRATION_REQUIRED` |
| 410 | `VERSION_UNAVAILABLE` |
| 413 | `FILE_TOO_LARGE` |
| 415 | `UNSUPPORTED_FILE_TYPE` |
| 429 | `RATE_LIMITED`（`details.retry_after_ms`） |
| 501 | `NOT_IMPLEMENTED` |
| 502 / 503 / 504 | `UPSTREAM_BAD_RESPONSE` / `UPSTREAM_UNAVAILABLE`、`QUEUE_UNAVAILABLE` / `UPSTREAM_TIMEOUT` |
| 500 | `INTERNAL_ERROR`（未预期异常，细节只在服务端日志） |
