# SSE 事件与取消语义

> **唯一依据：** `01-统一接口契约.md` §4、`02-统一数据与字段规范.md` §4。
> 端点：`POST /api/v1/workspaces/{workspace_id}/chat-sessions/{session_id}/message-streams`
> 请求头：`Accept: text/event-stream`、`X-CSRF-Token`、`Idempotency-Key`；请求体 `ChatQuestionInput{question, kb_ids}`。

## 1. 发送规则

- 服务端**先持久化本轮问题与运行 ID**，再开始输出。
- 任一所选知识库越权：**开流前**返回普通 JSON `403 FORBIDDEN`，不建立流。
- 只发送回答生成节点**已校验的正文**；改写、检索、重排、判断节点的中间内容不得进入 SSE。
- 后端只认本轮证据中合法的引用编号；标准拒答时引用集合为空。
- 事件 `seq` 严格递增，可用 `id: <run_id>:<seq>`。
- 轻量保活用 SSE 注释；发出 `run.finished` 后关闭连接。
- 断开连接按取消流程清理上游；P0 不提供断线续传，客户端用 `GET W/runs/{run_id}` 与消息接口查询落库内容。

## 2. 事件类型

| 事件 | `data` 类型 | 关键字段 | 规则 |
| --- | --- | --- | --- |
| `run.started` | `SseStarted` | `seq`、`run_id`、`request_id`、`question_message_id`、`answer_message_id` | 开流后首个业务事件 |
| `answer.delta` | `SseDelta` | `seq`、`run_id`、`text` | 仅回答节点已校验正文；拒答可发标准短文 |
| `answer.citation` | `SseCitation` | `seq`、`run_id`、`citation: CitationView` | 已核验的本轮引用；拒答无引用 |
| `run.error` | `SseError` | `seq`、`run_id`、`error: ApiError` | 超时/权限/模型异常；脱敏原因；随后必发终态 |
| `run.finished` | `SseFinished` | `seq`、`run_id`、`status: RunStatus`、`answer_kind: AnswerKind`、`answer_message_id` | 结束事件；终态先落库再发送；不允许 `RUNNING` |

`RunStatus = RUNNING / COMPLETED / CANCELLED / FAILED / TIMEOUT`。
`AnswerKind = ANSWER / REFUSAL / PARTIAL / NONE`。

- 无证据：`COMPLETED` + `REFUSAL`，引用为空。
- 取消/失败/超时：按已发送内容决定 `PARTIAL` 或 `NONE`。

## 3. 取消语义（AC-09.1 / AC-09.2）

- 客户端点击停止：界面 1 秒内停止追加增量，并调用 `POST S/runs/{run_id}/cancellation`。
- API 持久化取消意图并 `LISTEN/NOTIFY`（通知只带 `run_id`）；执行端重读已提交状态，短间隔补读弥补丢通知。
- 取消信号终止 LangGraph 运行与当前模型调用，关闭 LangChain 异步聊天流；保留已发送正文与已核验引用。
- 完成、取消、超时抢占时，条件更新只允许一次终结；已终态重复调用返回当前 `CancelView`（200）。
- 服务端证据需记录：请求到停流耗时、`CANCELLED` 终态、已发内容保留、上游终止。

## 4. 示例

```text
event: run.started
data: {"seq":1,"request_id":"...","run_id":"...","question_message_id":"...","answer_message_id":"..."}

event: answer.delta
data: {"seq":2,"run_id":"...","text":"当前授权知识库中未找到相关依据。"}

event: run.finished
data: {"seq":3,"run_id":"...","status":"COMPLETED","answer_kind":"REFUSAL","answer_message_id":"..."}
```

错误事件使用与 REST 相同的 `ApiError.code`，见 `docs/api/errors.md`。
