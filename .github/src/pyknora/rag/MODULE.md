# rag · C 域（M2 推理 / M5 检索 / M6 问答）

> 负责人：**C · 问答**
> 写入范围：`src/pyknora/rag/**`、迁移 `0200–0299`、`docs/api/sse.md`
> **接口、SSE 与字段以 01/02 为准。**

## 1. 边界

**负责：**

- 模型网关：LangChain `ChatDeepSeek` 异步流（`stream_chat`）、云 Embedding（`embed_texts`）、云 Rerank（`rerank`）、三类 `probe`。
- 检索：Jieba + `tsvector`/GIN 关键词路 + pgvector 余弦路；授权与生效版本前置过滤；融合、Rerank、硬阈值。
- 问答：LangGraph `StateGraph` 固定节点（改写 → 检索 → 重排 → 判断 → 生成）；双拒答；冲突并列。
- SSE：`run.started` / `answer.delta` / `answer.citation` / `run.error` / `run.finished`。
- 引用：编号校验、绑定、二次鉴权预览。
- 索引写入端口供 B 调用。

**不负责：** 解析与入库（B）、质量规则（D）、身份与运行记录（A）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| providers | `rag/providers/` | `stream_chat` / `embed_texts` / `rerank` / `probe` |
| retrieval | `rag/retrieval/` | `hybrid_search`、融合、阈值、`IndexWritePort` |
| qa | `rag/qa/` | 会话、LangGraph、SSE、取消 |
| citations | `rag/citations/` | 引用绑定与预览 |
| adapters | `rag/adapters/` | 对外端口实现 |

## 3. 端口

**提供：** `ModelProviderPort`（A 探测、B 入库 Embedding）、`RetrievalPort`（本域、D 评测）、`IndexWritePort`（B）、`ChatScopePort`（A）。

**消费：** `AuthzPort`、`ModelConfigPort`、`RunPort`（A）、`ContentReader.active_scope/get_excerpt`（B）。

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `chat_sessions` | `owner_user_id`、`workspace_id`、标题 | `0200–0299` |
| `chat_messages` | 同会话 `ordinal` 唯一；`answer_kind`、`visibility` | `0200–0299` |
| `citation_bindings` | `(message_id, number)` 唯一；绑定 `SourceRef` | `0200–0299` |
| `search_entries` | `(workspace_id, version_id, chunk_id, embedding_config_id)` | `0200–0299` |

## 5. 接口规范

基础路径 `/api/v1`；`W = /workspaces/{workspace_id}`，`S = W/chat-sessions/{session_id}`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `W/chat-sessions` | 列表 / 创建（仅本人会话） |
| GET | `S` | 会话详情 |
| GET | `S/messages` | 分页；逐条复核证据授权 |
| POST | `S/message-streams` | SSE；任一所选库越权，开流前 403 |
| GET | `S/citations/{citation_id}` | 引用预览，实时二次鉴权 |

**图行为：**

- 授权通过后注入 `ExecutionContext`（`request_id`、`workspace_id`、授权 `kb_ids`、预算）。
- **首轮直接检索，后续按需改写一次**；召回、重排、生成为有界节点。
- 无有效候选 → `COMPLETED` + `REFUSAL`，引用为空。
- 证据不足 → 拒答；冲突 → 并列呈现各条款与适用范围。
- 只输出生成节点已校验正文；只绑定本轮合法引用编号。

## 6. 技术栈

- LangGraph `StateGraph` + LangChain `ChatDeepSeek`；Embedding/Rerank 独立异步 HTTPS 客户端。
- PostgreSQL + pgvector（余弦）+ `tsvector`/GIN + Jieba。
- FastAPI `StreamingResponse`（`text/event-stream`）；Nginx 关闭缓冲。
- 取消：`RunPort` + `LISTEN/NOTIFY`；关闭 LangChain 流。
- 测试：pytest + `mocks/deepseek|embeddings|rerank` + 种子 + Fake 端口。

## 7. 任务

P0 问答在 API 进程内流式完成；Worker 仅承接可选重索引/预热（与 B 协调）。

## 8. 单元测试

```powershell
make test-rag
# 等价于：uv run pytest src/pyknora/rag
```

| 测试 | 覆盖 |
| --- | --- |
| `providers/tests` | 流式分片顺序、取消关闭、Embedding 维度/顺序、Rerank 标识与有限评分、错误归一、`probe` |
| `retrieval/tests` | 租户/库/生效版本过滤、融合去重、硬阈值、`no_evidence` |
| `qa/tests` | 节点与分支、首轮直检/改写一次、双拒答、冲突、取消部分保留、SSE 顺序与 `AnswerKind` |
| `citations/tests` | 伪造编号、撤权、覆盖后失效 |
| `tests/test_qa_citation_flow.py` | 会话→检索→流式→引用全链路（全 Fake） |

## 9. 分阶段交付

| 阶段 | 任务 | 验收 |
| --- | --- | --- |
| 阶段 1 | `C-01` 契约与样例 | 成功/失败样例齐全 |
| 阶段 2 | `C-02` 三类适配与探测 | 流关闭、维度、评分 |
| 阶段 2 | `C-03` 双路检索与索引端口 | 过滤与基准 |
| 阶段 3 | `C-04` LangGraph 与 SSE | 拒答、冲突、终态 |
| 阶段 3 | `C-05` 引用与历史过滤 | 403/404/410 |
| 阶段 4 | `C-06` 调优、压测、真实取消 | P95 与上游终止 |
| 阶段 5 | `C-07` 复验 | 引用/拒答/取消报告 |

## 10. 验收标准

- s05 混合问答、拒答、引用、冲突；s06 取消（1 秒停更）与唯一终态。
- SSE 顺序符合契约；`run.finished` 不允许 `RUNNING`。
- 检索不跨租户/知识库/未发布版本；阈值以下不进入生成。
- 引用不可伪造；撤权/删除/覆盖后 403/410。
- 模型探测失败不可被启用。

## PRD 追踪

| 任务 | PRD | 场景 |
| --- | --- | --- |
| `C-01` | `FR-006/007` 契约与样例 | — |
| `C-02` | `FR-002` 推理侧、`AC-10.1/10.3` | s07 |
| `C-03` | `FR-006`、`US-06`、`AC-06.1`、`AC-07.1/07.3` | s05 |
| `C-04` | `FR-007`、`US-06/08/09`、`AC-06.1/06.2`、`AC-08.1/08.2`、`AC-09.1` | s05、s06 |
| `C-05` | `FR-007`、`US-07`、`AC-07.1`~`07.3` | s05 |
| `C-06` | `FR-006/007/008`、`AC-09.1/09.2`、§8.1 | s05、s06 |
| `C-07` | `AC-06/07/08/09`、§8.1 | 发布门禁 |
