# 前端对接说明（一页）

> 目标：按本文用接口工具（或前端）从登录走到流式问答。示例以 PowerShell `curl.exe` 与浏览器 `fetch` 为准。
> 基础路径 `/api/v1`；除 SSE 外均为 JSON。

## 0. 会话与 CSRF

- 登录成功后服务端下发 HttpOnly 会话 Cookie；前端所有请求都要带 Cookie（`credentials: "include"`）。
- 变更类请求（POST/PUT/PATCH/DELETE）必须带 CSRF 头，值取自 `GET /auth/csrf`：
  - 响应：`{"data":{"csrf_token":"..."},"request_id":"..."}`
  - 请求头名默认 `X-CSRF-Token`（可由部署配置）。
- 登录成功后 CSRF 会轮换：重新取一次 `/auth/csrf`。

## 1. 登录

```powershell
$csrf = (curl.exe -s -c cookies.txt http://HOST/api/v1/auth/csrf | ConvertFrom-Json).data.csrf_token
curl.exe -s -b cookies.txt -c cookies.txt -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" `
  -d '{"username":"admin","password":"你的口令"}' http://HOST/api/v1/auth/login
```

- 成功：`{"data":{"user":{...},"workspaces":[...]},"request_id":"..."}`
- 账号待审核 / 被拒绝：403 `ACCOUNT_PENDING` / `ACCOUNT_REJECTED`；口令错误或限流：401 / 429。

## 2. 选工作区

- `GET /workspaces`（管理包络 `{data:{items,next_cursor}}`）。
- 后续所有业务路径都带 `/workspaces/{workspace_id}`。

## 3. 配模型（可选）

局域网演示默认由环境变量提供 mock 模型，可跳过本节。接真实模型：

1. `POST /workspaces/{w}/model-configs/{TYPE}/versions`
   body：`{"provider":"openai_compatible","endpoint":"https://.../v1","model_name":"...","api_key":"...","timeout_ms":60000}`
   其中 `TYPE` 为 `CHAT / EMBEDDING / RERANK / VISION`（OCR 用本地 RapidOCR，不需配置）。
2. `POST .../versions/{id}/probe` → `{"data":{"ok":true,...}}`
3. `POST .../versions/{id}/activation` 启用。

## 4. 建知识库

```powershell
curl.exe -s -b cookies.txt -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" `
  -d '{"name":"制度库","description":"演示"}' http://HOST/api/v1/workspaces/$w/knowledge-bases
```

仅管理员可建库；普通用户 403。返回 `KbView`（`kb_id`）。

## 5. 上传

`POST /workspaces/{w}/knowledge-bases/{kb}/documents/upload`，`multipart/form-data`，字段名 `file`。

- 新内容：`201` `{"job_id":"...","verdict":"NEW","document_id":"...","version_id":"...","content_sha256":"...","job_status":"QUEUED"}`
- 内容未变：`200`，`verdict="UNCHANGED"`、`job_id=null`
- 超限 413；类型不支持（含 `.doc`）415；队列不可用 503（可重试）。
- 支持：txt / md / pdf / docx / html；图片 png / jpg / jpeg / bmp / tif / tiff / webp。

## 6. 轮询任务

`GET /workspaces/{w}/ingestion-jobs/{job_id}` → `JobStatusView`：

```json
{"job_id":"...","status":"RUNNING","stage":"OCR","attempt_no":1,
 "failure_reason":null,"error_class":null,"will_retry":false,"next_retry_at":null}
```

- `status`：`QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED`。
- 阶段可能看到 `PARSE / OCR / OCR_REVIEW / VISION / VISION_REVIEW / CHUNK / EMBED / INDEX / PUBLISH / DONE`。
- 失败后可 `POST .../ingestion-jobs/{job_id}/retry`（仅 FAILED 可重试）。

## 7. 检索

`POST /workspaces/{w}/retrieval/search`

```json
{"query":"住宿费上限","kb_ids":["..."],"mode":"hybrid","top_k":5}
```

- `mode`：`hybrid`（默认）/ `vector`。
- 响应：`{"query":"...","total":2,"items":[{ref,text,locator,title,score,rank}],"retrieval":{...}}`
- 普通用户只会命中自己上传的文档。

## 8. 流式问答（SSE）

`POST /workspaces/{w}/qa/ask`，body 带 `"stream": true`。浏览器 `EventSource` 不支持 POST，
请用 `fetch` + 读取流：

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
  // 按 "\n\n" 切帧，解析 id / event / data 三行
}
```

事件顺序（终态恰好一次）：

| 事件 | data |
| --- | --- |
| `meta` | `{"run_id","conversation_id","budget":{"deadline_at","max_output_tokens"}}` |
| `delta` | `{"text":"增量片段"}`（多次） |
| `citations` | `{"items":[{ref,locator,title,rank,quote_hash}]}`（**不含正文**） |
| `done` | `{"run_id","status","answer_kind","answer","usage"}` |
| `error` | `{"run_id","error":{"code","message"}}` |

- `status`：`COMPLETED / CANCELLED / TIMEOUT / FAILED`；`answer_kind`：`ANSWER / REFUSAL / PARTIAL / NONE`。
- 无证据：仍返回 `meta → delta(固定拒答) → citations([]) → done(NONE)`。
- 取消：记住 `meta.run_id`，调 `POST /workspaces/{w}/qa/runs/{run_id}/cancel`；客户端断开不等于后端取消。

## 9. 同步问答（可选）

同一端点 `stream:false`（默认），返回：

```json
{"query":"...","answer":"...","answer_kind":"ANSWER","grounded":true,
 "status":"COMPLETED","run_id":"...","conversation_id":"...",
 "citations":[{"ref":{},"locator":{},"title":"...","rank":1,"quote_hash":"64位十六进制"}],
 "usage":{"evidence":3,"citation_count":1,"output_chars":42}}
```

## 10. 引用原文与错误

- 打开引用：`POST /workspaces/{w}/retrieval/excerpts`，body 为 `citation.ref`，可加
  `?quote_hash=...` 复核；不一致返回 410。
- 错误包络：`{"error":{"code","message","retryable","details"},"request_id":"..."}`。
- 常见状态码：400 参数、401 未登录、403 越权/CSRF、404 不存在、409 状态冲突、410 引用失效、
  413 文件过大、415 类型不支持、429 限流、503 依赖或队列不可用。
