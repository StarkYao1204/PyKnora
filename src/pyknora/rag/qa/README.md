# qa · 会话与流式问答

> 所属：C 域 rag · 负责人 C

## 1. 职责

- 会话与消息持久化；历史消息与引用查询。
- LangGraph `StateGraph` 固定流程：`rewrite → retrieve → rank → decide → generate`。
- SSE：消费 LangGraph `astream`，发出五类事件与终态；取消传播；部分内容保留。
- 运行协作：经 `RunPort` 创建与终结运行。

**不做：** 引用预览（`citations`）、检索实现（`retrieval`）、模型适配（`providers`）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/chat-sessions` | 列表/创建（绑定已选且授权的知识库） |
| `POST` | `/chat-sessions/{id}/message-streams` | SSE |
| `GET` | `/chat-sessions/{id}/messages` | 历史消息与引用编号 |

**图行为：**

- 授权通过后注入 `request_id`、`workspace_id`、已授权 `kb_id` 与执行预算。
- **首轮直接检索，后续按需改写一次**；候选召回、重排、生成均为有界节点。
- 无有效候选 → 标准拒答（引用为空），不提示其他工作区存在相似资料。
- 证据不足 → 拒答；证据冲突 → 并列呈现各条款与适用范围。
- 网页与文件文本按证据数据处理，System Prompt 严格限定依据。

**SSE 事件顺序：** `run.started` → `delta`* → `citation`* → (`error`?) → `finished`。只输出生成节点正文；后端只认本轮合法引用编号。

## 3. 依赖

- 表：`chat_sessions`、`chat_messages`（迁移 `0200–0299`）。
- 端口：`AuthzPort`、`ModelConfigPort`、`RunPort`（A）、`ContentReader`（B）、`RetrievalPort`（本域）。
- 契约：`contracts/qa.py`、`contracts/sse.py`。

## 4. 技术栈

- LangGraph 状态图 + 检查点；LangChain 异步流式生成。
- FastAPI `StreamingResponse`；Nginx 关闭代理缓冲。
- SQLAlchemy 2.x async。
- 测试：pytest + Fake 模型/检索 + SSE 客户端断言事件序列。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/qa/tests
```

- 节点与分支：首轮直检、后续改写一次、无证据拒答、证据不足拒答。
- 冲突：多源矛盾时并列，不臆造结论。
- 取消：1 秒内停止新增，发 `finished(cancelled)`，保留已发送内容与已核验引用。
- SSE：顺序与终态唯一；错误后必有 `finished`；只输出生成节点正文。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D13 | 会话与消息、基础生成 |
| D14 | LangGraph 五节点与判断 |
| D15 | SSE 五事件与终态 |
| D16 | 取消传播与部分保留 |
| D17+ | s05、s06 |

## 7. 验收标准

- s05 问答与拒答、s06 取消与终态通过。
- 任意时点断开连接都能得到终态与已生成内容。
- 会话历史、改写输入与引用编号均受当前授权范围约束。
- 单测不依赖真实模型与真实检索（全 Fake）。
