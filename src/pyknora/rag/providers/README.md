# providers · 模型适配与推理网关

> 所属：C 域 rag · 负责人 C

## 1. 职责

- 聊天：LangChain + `langchain-deepseek`（`ChatDeepSeek` 异步流式），暴露统一 `stream_chat`。
- Embedding：独立异步 HTTPS 客户端，暴露 `embed_texts`（批量、维度校验、顺序保持）。
- Rerank：独立异步 HTTPS 客户端，暴露 `rerank`（候选标识保持、有限评分）。
- 真实探测 `probe`：聊天覆盖真实流式响应，Embedding 校验维度，Rerank 校验候选标识与评分。
- 错误归一：超时 / 限流 / 鉴权 / 载荷错误 → 稳定错误码。

**不做：** 配置存储与加密（A）、检索策略（`retrieval`）。

## 2. 接口规范

`ModelProviderPort`（`contracts/ports.py`）：

| 方法 | 说明 |
| --- | --- |
| `stream_chat(runtime, messages, budget)` | 返回增量迭代器；支持中途取消与连接关闭 |
| `embed_texts(runtime, texts)` | 返回与输入等长的向量；维度与配置一致 |
| `rerank(runtime, query, candidates)` | 返回带原始标识的评分 |
| `probe(runtime)` | 三类探测，返回 `ProbeResult` 与指纹 |

约定：

- 调用时绑定当前租户与配置版本（`ModelRuntime`）。
- 超时来自预算；取消信号 200ms 内生效；不得吞掉流内错误。
- 出站只发送最小必要输入（问题/切片/授权候选/已核验上下文）。

## 3. 依赖

- 契约：`contracts/model_config.py`（`ModelRuntime`、`ProbeResult`）、`contracts/runtime.py`（`RunContext`）。
- 共享：`shared/observability`（出站日志脱敏）。
- Mock：`mocks/deepseek`、`mocks/embeddings`、`mocks/rerank`。

## 4. 技术栈

- LangChain `ChatDeepSeek`（异步流式）+ httpx（Embedding/Rerank 直连）。
- SSE/chunk 解析；取消通过异步任务取消与连接关闭。
- 测试：pytest + HTTP mock 服务 + 可控时钟与预算。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/providers/tests
```

- 聊天分片顺序与拼接一致；取消后连接关闭、无残留任务。
- Embedding 批量顺序、维度不符报错、空输入。
- Rerank 候选缺失、评分越界、标识对齐。
- `probe` 三类：流式响应、维度、标识与评分。
- 超时/限流/鉴权错误映射为稳定错误码。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D04 | `stream_chat` 与错误归一 |
| D05 | `embed_texts` 与维度校验 |
| D06 | `rerank` 与标识保持 |
| D07 | `probe` 三类探测（配合 A 的 s07） |

## 7. 验收标准

- s07 探测隔离通过（与 A 联调）。
- 流式取消后无后台任务、无连接泄漏。
- 所有外部错误都有稳定错误码且 `retryable` 标注正确。
- 日志不含密钥、完整提示词或受限正文。
