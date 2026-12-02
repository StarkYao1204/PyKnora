# providers · 模型适配与推理网关

> 所属：C 域 rag · 负责人 C · 依据 01 §5、02 §4

## 1. 职责

- `stream_chat`：LangChain `ChatDeepSeek` 异步流；取消时关闭流。
- `embed_texts`：独立异步 HTTPS 客户端；批量保持输入顺序、维度固定。
- `rerank`：独立异步 HTTPS 客户端；校验候选身份、拒绝重复/非有限评分。
- `probe`：`CHAT` 验证有效流、`EMBEDDING` 校验维度、`RERANK` 校验候选 ID 与有限评分。
- 错误归一：`RATE_LIMITED` / `UPSTREAM_TIMEOUT` / `UPSTREAM_UNAVAILABLE` / `UPSTREAM_BAD_RESPONSE`。

**不做：** 配置存储与加密（A）、检索策略（`retrieval`）。

## 2. 接口规范

| 方法 | 输入 → 输出 | 说明 |
| --- | --- | --- |
| `probe(runtime)` | `ModelRuntime` → `ProbeResult` | 三类真实探测，绑定配置指纹 |
| `stream_chat(ctx, input, cancel)` | `ExecutionContext`/`ChatModelInput`/`CancelSignal` → 异步 `ModelDelta` | 分片不直接映射用户 SSE |
| `embed_texts(ctx, texts, migration_plan?)` | 文本 → `EmbeddingBatch{model_config_id,dimension,vectors}` | 顺序保持；混入其他配置拒绝 |
| `rerank(ctx, query, candidates)` | 授权候选 → `RankedCandidate{chunk_id,score,rank}` | `rank` 从 1 起；拒绝未知/重复候选 |

约定：

- 调用绑定当前租户与配置版本；`ModelRuntime.api_key` 为短生命周期密钥，禁止序列化与普通日志。
- 超时来自预算；取消 200ms 内生效；不吞流内错误。
- 出站只发最小必要输入：问题/切片/授权候选/已核验上下文。

## 3. 依赖

- 契约：`contracts/model_config.py`、`contracts/runtime.py`、`contracts/qa.py`。
- 共享：`shared/observability`（出站脱敏）。
- Mock：`mocks/deepseek`、`mocks/embeddings`、`mocks/rerank`。

## 4. 技术栈

- LangChain `ChatDeepSeek` + httpx；SSE/chunk 解析；异步取消。
- 测试：pytest + HTTP mock + 可控时钟与预算。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/providers/tests
```

- 聊天分片顺序与拼接；取消后连接关闭、无残留任务。
- Embedding 顺序、维度不符、空输入。
- Rerank 候选缺失、评分越界、标识对齐。
- `probe` 三类行为与失败原因。
- 超时/限流/鉴权映射为契约错误码。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | `stream_chat` 与错误归一 |
| 阶段 2 | `embed_texts` 与维度 |
| 阶段 2 | `rerank` 与标识 |
| 阶段 2 | `probe`（配合 A 的 s07） |

## 7. 验收标准

- s07 探测隔离通过。
- 流式取消无后台任务、无连接泄漏。
- 外部错误均有稳定错误码与 `retryable`。
- 日志不含密钥、完整提示词或受限正文。
