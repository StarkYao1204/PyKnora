# rag · C 域（M2 推理 / M5 检索 / M6 问答）

> 负责人：**C · 问答**
> 写入范围：`src/pyknora/rag/**`、本域迁移（`0200–0299`）、`docs/api/sse.md`
> 复核人：C 主笔，A 复核对齐会话/运行，B 复核内容读取与索引写入，D 复核评测口径

## 1. 边界

**负责：**

- 模型网关：LangChain 聊天（首批 `langchain-deepseek` / `ChatDeepSeek` 异步流式）、云 Embedding、云 Rerank；统一错误归一。
- 检索：Jieba + `tsvector`/GIN 关键词路 + pgvector 余弦路；融合、Rerank 硬阈值、授权过滤。
- 问答：LangGraph `StateGraph` 固定节点（改写 → 检索 → 重排 → 判断 → 生成），拒答与冲突并列。
- SSE：LangGraph `astream` → 应用 SSE 五类事件；取消与部分内容保留。
- 引用：编号核验、二次鉴权、失效状态。

**不负责：** 文档解析与入库（B）、质量决策（D）、身份与运行记录实现（A）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| providers | `rag/providers/` | `stream_chat` / `embed_texts` / `rerank` / `probe` |
| retrieval | `rag/retrieval/` | `hybrid_search`、融合、阈值、`IndexWritePort` |
| qa | `rag/qa/` | 会话、LangGraph、SSE、取消 |
| citations | `rag/citations/` | 引用绑定与预览 |
| adapters | `rag/adapters/` | 对外端口实现 |

## 3. 端口

**提供：** `ModelProviderPort`（A 探测）、`RetrievalPort`（C、D）、`IndexWritePort`（B）、`ChatScopePort`（A）。

**消费：** `AuthzPort`、`ModelConfigPort`、`RunPort`（A）、`ContentReader`（B）。

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `chat_sessions` | 会话（归属 workspace + user） | `0200–0299` |
| `chat_messages` | 消息与终态 | `0200–0299` |
| `citation_bindings` | 角标 → 文档/版本/切片 | `0200–0299` |
| 向量表 / 关键词索引 | 含 `workspace_id`、`version_id`、`embedding_config_id`、维度 | `0200–0299` |

## 5. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/chat-sessions` | 列表/创建（绑定已选授权知识库） |
| `POST` | `/chat-sessions/{id}/message-streams` | SSE |
| `GET` | `/chat-sessions/{id}/messages` | 历史消息与引用 |
| `GET` | `/citations/{citation_id}` | 引用预览（二次鉴权） |

**图节点与预算（`qa/graph.py`）：**

1. `rewrite`：读取授权历史，后续轮次按需改写**一次**；首轮直接检索。
2. `retrieve`：调租户 Embedding，并行向量与关键词召回。
3. `rank`：融合候选，调租户 Rerank，应用**硬阈值**。
4. `decide`：无有效候选 → 标准拒答（引用为空）。
5. `generate`：复核授权、按预算组装带编号证据，LangChain 流式生成并校验输出；证据不足 → 拒答；冲突 → 并列呈现。

**SSE 事件：** `run.started` → `delta`* → `citation`* → (`error`?) → `finished`。只输出生成节点正文。

## 6. 技术栈

- 编排：LangGraph `StateGraph`（嵌入 API 进程）+ LangChain（`ChatDeepSeek` 异步流式）。
- Embedding / Rerank：独立异步 HTTPS 客户端。
- 存储：PostgreSQL + pgvector（余弦）+ `tsvector`/GIN + Jieba。
- 传输：FastAPI `StreamingResponse`（`text/event-stream`）；Nginx 关闭缓冲。
- 取消：`RunPort` + `LISTEN/NOTIFY`；关闭 LangChain 异步流。
- 测试：pytest + `mocks/deepseek|embeddings|rerank` + 种子数据 + Fake 端口。

## 7. 任务（Worker）

P0 问答在 API 进程内流式完成；Worker 仅承接可选的重索引/预热任务（与 B 协调注册）。

## 8. 单元测试

```powershell
make test-rag
# 等价于：uv run pytest src/pyknora/rag
```

| 测试 | 覆盖 |
| --- | --- |
| `providers/tests` | 流式分片顺序、取消关闭、Embedding 维度/批量顺序、Rerank 候选标识与评分、错误归一、探测 |
| `retrieval/tests` | 租户/知识库/版本过滤、融合去重、硬阈值、空结果 |
| `qa/tests` | 节点与分支、首轮直检/后续改写一次、拒答、冲突并列、取消保留部分、SSE 顺序与终态 |
| `citations/tests` | 伪造编号、撤权、覆盖后失效 |
| `tests/test_qa_citation_flow.py` | 会话→检索→流式→引用全链路（全 Fake） |

## 9. 分阶段交付

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| D01–D03 | 契约参与冻结（QA DTO、SSE 五事件）；Fake 模型与检索 | 契约测试绿 |
| D04–D08 | providers 三类适配 + 探测 | 分片/维度/评分单测绿 |
| D09–D12 | retrieval 双路 + 融合 + 阈值 | 过滤与阈值单测绿 |
| D13–D18 | qa LangGraph + SSE + 取消 | s05、s06 通过 |
| D19–D24 | citations + 真实内容读取接入 | 引用鉴权与失效通过 |
| D25–D27 | 评测口径复验 | 证据齐全 |

## 10. 验收标准

- s05 混合问答、拒答、引用、冲突；s06 取消（1 秒内停更）与唯一终态。
- SSE 顺序严格符合契约；任意时刻断开都能得到终态。
- 检索不跨租户/知识库/未发布版本；阈值以下不进入生成。
- 引用编号不可伪造；撤权/删除/覆盖后预览返回 403/410。
- 模型探测失败不得被启用（与 A 联调验证）。
