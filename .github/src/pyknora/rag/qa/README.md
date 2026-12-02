# qa · 会话与流式问答

> 所属：C 域 rag · 负责人 C · 依据 01 §4、02 §4

## 1. 职责

- 会话与消息持久化；历史与引用查询。
- LangGraph `StateGraph`：`rewrite → retrieve → rank → decide → generate`。
- SSE 五类事件；取消传播；部分内容保留。
- 运行协作：`RunPort.start/finish`。

**不做：** 引用预览（`citations`）、检索（`retrieval`）、模型适配（`providers`）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `W/chat-sessions` | 列表 / 创建（仅本人会话） |
| GET | `S` | 会话详情 |
| GET | `S/messages` | 分页；`ChatMessageView` 含 `answer_kind`、`visibility`、`citations` |
| POST | `S/message-streams` | `ChatQuestionInput{question,kb_ids}`；SSE |

**图行为：**

- 授权通过后注入 `ExecutionContext`；首轮直接检索，后续最多改写一次。
- 召回 → 融合 → Rerank → 硬阈值；无有效候选即标准拒答。
- 提交证据前再次授权并核对版本；按预算裁剪。
- 只依赖提供的证据生成；引用号只绑定本轮候选；伪造编号过滤。
- `AnswerKind`：`ANSWER` / `REFUSAL` / `PARTIAL` / `NONE`。

**SSE：** `run.started` → `answer.delta`* → `answer.citation`* → (`run.error`?) → `run.finished`；`finished.status` 不允许 `RUNNING`。

## 3. 依赖

- 表：`chat_sessions`、`chat_messages`、`citation_bindings`。
- 端口：`AuthzPort`、`ModelConfigPort`、`RunPort`（A）、`ContentReader`（B）、`RetrievalPort`（本域）。
- 契约：`contracts/qa.py`、`contracts/sse.py`。

## 4. 技术栈

- LangGraph 状态图 + LangChain 异步流；FastAPI `StreamingResponse`。
- SQLAlchemy 2.x async；Nginx 关闭缓冲。
- 测试：pytest + Fake 模型/检索 + SSE 客户端断言序列。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/qa/tests
```

- 首轮直检、后续改写一次、无证据拒答、证据不足拒答。
- 冲突并列，不臆造结论。
- 取消：1 秒内停止新增；发送 `run.finished`（`CANCELLED`）；保留已发正文与引用；`AnswerKind` 为 `PARTIAL`/`NONE`。
- SSE 顺序与终态唯一；`run.error` 后必有终态；只输出生成节点正文。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 3 | 会话/消息、基础生成 |
| 阶段 3 | 五节点与判断 |
| 阶段 3 | SSE 五事件与终态 |
| 阶段 3 | 取消与部分保留 |
| 阶段 3 起 | s05、s06 |

## 7. 验收标准

- s05 问答与拒答、s06 取消与终态通过。
- 任意时点断开都能得到终态与已生成内容。
- 历史、改写输入、引用均受当前授权约束。
- 单测全 Fake，不连真实模型与检索。
