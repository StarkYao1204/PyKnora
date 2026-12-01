# SSE 事件与取消语义

> 端点：`POST /api/chat-sessions/{id}/message-streams`
> 响应：`text/event-stream`；Nginx 需关闭代理缓冲（`proxy_buffering off`）。
> 依据 `docs/architecture/overview.md` §7.2、§10.1。

## 1. 与 LangGraph 的映射

- 每轮问答 = 一次 LangGraph `StateGraph` 运行；FastAPI 消费 LangGraph `astream` 事件。
- **只向用户输出"回答生成节点"的正文**；改写、检索、重排、判断节点的中间内容不得进入 SSE。
- 后端只认本轮证据中合法的引用编号；标准拒答时引用集合为空。

## 2. 事件类型（`contracts/sse.py`）

| 事件 | 载荷 | 说明 |
| --- | --- | --- |
| `run.started` | `run_id`、`message_id`、`session_id` | 必为首个事件 |
| `delta` | `text`、`seq` | 增量文本，可多次 |
| `citation` | `citation_id`、`SourceRef`、`snippet`、`ordinal` | 已核验引用 |
| `error` | `code`、`message`、`retryable` | 可选；之后仍必须有 `finished` |
| `finished` | `status`、`usage`、`duration_ms` | 必为最后事件 |

`status` 取值与运行终态一致：`completed` / `cancelled` / `failed` / `timeout`。

## 3. 顺序约束

1. 首个事件必须是 `run.started`。
2. 最后一个事件必须是 `finished`，且只出现一次。
3. `citation` 不得早于首个 `delta`；`ordinal` 在消息内唯一且递增。
4. `error` 之后不得再出现 `delta`。
5. 部分输出只保留已发送的正文与已核验的引用。

## 4. 取消语义（AC-09.1 / AC-09.2）

- 用户点击停止：界面**1 秒内**停止追加增量，并提交经租户和会话鉴权的取消请求。
- API 持久记录取消意图；以 PostgreSQL `LISTEN` / `NOTIFY` 唤醒执行进程；通知只携带运行标识，执行进程读取已存状态，并用短间隔检查弥补通知丢失。
- 取消信号终止 LangGraph 运行和当前模型调用，**关闭 LangChain 异步聊天流**，保留已发送内容，记录 `CANCELLED`。
- 客户端断开连接 = 取消意图；服务端仍须写入唯一终态。
- 完成、取消、超时抢占时，只有一次终结生效。

## 5. 示例

```text
event: run.started
data: {"run_id":"...","message_id":"...","session_id":"..."}

event: delta
data: {"seq":1,"text":"根据"}

event: delta
data: {"seq":2,"text":"《制度 V2》第 3 页"}

event: citation
data: {"citation_id":"...","ordinal":1,"source_ref":{"doc_id":"...","version_id":"...","locator":{"kind":"page","page":3}},"snippet":"..."}

event: finished
data: {"status":"completed","usage":{"prompt_tokens":...,"completion_tokens":...},"duration_ms":1234}
```

## 6. 错误

SSE 内的 `error.code` 与 REST 错误码一致，见 `docs/api/errors.md`。鉴权失败发生在建立流之前，按普通 REST 返回 401/403。
