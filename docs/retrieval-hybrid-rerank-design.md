# 混合检索 + Reranker 精排设计（M5 retrieval）

> 状态：**已实现**（2026-12-03），实现与本文的差异见第 11 节。
> 范围：`src/pyknora/modules/retrieval/`、`src/pyknora/modules/models/providers/`、`app/container.py`。
> 目标：在现有双路召回之上补一条「去重 → RRF 融合 → Reranker 精排 → 阈值筛选」的链路，且精排不可用时自动降级。

---

## 1. 目标与非目标

**目标**

- 两路召回（向量 + 全文）结果合并前先按片段标识去重。
- 用 RRF 融合两路排名，不依赖两路分数的量纲可比性。
- 融合后调用外部 Reranker 对候选做精细重排。
- Reranker 未配置、调用失败、超时、返回格式异常时，**自动降级为纯 RRF 排名**，检索不中断。
- 最终证据支持可配置的相关性阈值。
- 降级状态对调用方可见（HTTP 响应外层）。
- 复用项目已有的检索、鉴权、模型配置链路，不引入 LangChain。

**非目标**

- 不改 `contracts/retrieval.py` 中 `Evidence` 的形状。
- 不改 `qa/api.py` 的问答入口行为（仍拿到 `list[Evidence]`）。
- 不引入新的向量数据库、Elasticsearch 或 BM25 实现。
- 本次不做 ANN 索引（HNSW / IVFFlat），见第 9 节风险。

---

## 2. 现状盘点（可复用的部分）

| 能力 | 位置 | 现状 | 本次处理 |
| --- | --- | --- | --- |
| 双路召回，单条 SQL `UNION ALL` | `modules/retrieval/repository.py:142` | 已实现，向量 `<=>` 与全文 `@@` 共享同一版本快照 | 直接复用 |
| 向量召回 | `modules/retrieval/vector.py:17` | pgvector 余弦精确检索，无 ANN 索引 | 直接复用 |
| 关键词召回 | `modules/retrieval/keyword.py:16` | jieba 分词 + `plainto_tsquery('simple')` + `ts_rank` | 直接复用 |
| RRF 融合 | `modules/retrieval/fusion.py:24` | 已实现，`k=60` 硬编码在表达式里 | 参数化 `k`，行为不变 |
| 二次鉴权读原文 | `modules/retrieval/service.py` `hybrid_search` | 逐条 `get_excerpt`，失败即跳过 | 复用，读取条数调整 |
| 模型配置链路 | `modules/models/adapters/model_config.py:79` | `ModelType.RERANK` 已支持 DB 配置 + `.env` 兜底 | 直接复用 |
| 检索参数 | `app/container.py:70` | 工作区级 `(top_k, min_score)` 覆盖 | 复用，语义收敛为精排阈值 |
| 重复的装配代码 | `app/container.py:82` 与 `modules/retrieval/api.py:47` | 两份几乎一致的闭包 | 收敛到容器一处 |

**关键缺口**：`ModelProviderPort.rerank` 在 `contracts/models.py:155` 只有 Protocol 签名，
`Settings` 里的 `RERANK_*` 配置没有任何消费方。本次补上实现。

---

## 3. 总体流程

```mermaid
flowchart TD
    Q[用户问题] --> E[查询向量化<br/>EmbeddingProvider]
    E --> SQL[单条 SQL<br/>授权范围 + 生效版本 + 代次过滤]
    SQL --> V[向量路<br/>embedding &lt;=&gt; q，取 top 20]
    SQL --> K[全文路<br/>keyword_terms @@ q，ts_rank 取 top 20]
    V --> U[UNION ALL]
    K --> U
    U --> D[按 SourceKey 去重 + RRF 融合 k=60]
    D --> P[取候选池 top 30]
    P --> X[逐条读原文<br/>二次鉴权]
    X --> G{Reranker}
    G -->|正常返回| RR[精排打分 0~1]
    G -->|未配置 / 超时 / 异常 / 格式错| FB[保留 RRF 分数]
    RR --> F1[精排阈值<br/>RETRIEVAL_MIN_SCORE]
    FB --> F2[降级阈值<br/>RETRIEVAL_RRF_MIN_SCORE]
    F1 --> O[Evidence 输出<br/>score + rank 重编号]
    F2 --> O
```

### 3.1 调用时序

```mermaid
sequenceDiagram
    participant API as retrieval/api
    participant C as Container
    participant S as RetrievalService
    participant DB as PostgreSQL
    participant RP as RerankProvider
    participant RK as Rerank 服务

    API->>C: authorized_search_with_trace(ctx, kb_ids, query)
    C->>C: authz.require_kbs + active_scope
    C->>S: search(active_scope, query, budget)
    S->>S: embed_query
    S->>DB: 双路召回（单条 UNION ALL）
    DB-->>S: list[IndexHit]
    S->>S: 按 SourceKey 去重 + RRF
    loop 候选池前 N 条
        S->>DB: get_excerpt（二次鉴权）
        DB-->>S: 原文 / 拒绝
    end
    S->>RP: rerank(query, documents)
    RP->>RK: POST {endpoint}/rerank
    alt 正常
        RK-->>RP: results[index, relevance_score]
        RP-->>S: list[float]
        S->>S: 按精排分数排序 + 阈值筛选
    else 超时 / 异常 / 未配置
        RP-->>S: None 或抛异常
        S->>S: 保留 RRF 顺序 + RRF 阈值筛选
    end
    S-->>C: RetrievalOutcome(evidence, trace)
    C-->>API: RetrievalOutcome
    API-->>API: SearchResponse(query, total, items, retrieval)
```

---

## 4. 数据结构

### 4.1 复用（不改）

```python
class SourceKey(NamedTuple):        # fusion.py
    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_id: UUID

@dataclass(frozen=True, slots=True)
class IndexHit:                     # fusion.py，两路召回的单条结果
    source: SourceKey
    route: Literal["vector", "keyword"]
    score: float

class Evidence(BaseModel):          # contracts/retrieval.py，对外形状不变
    ref: SourceRef
    text: str
    locator: SourceLocator
    title: str
    score: float
    rank: int
```

### 4.2 新增（模块内部）

```python
# modules/retrieval/rerank.py
RerankCall = Callable[[UUID, str, Sequence[str]], Awaitable[list[float] | None]]
# 首参是 workspace_id（不传 AuthContext，避免检索模块依赖身份契约）；
# 返回 None 表示「未配置」，抛异常表示「调用失败」

@dataclass(frozen=True, slots=True)
class RerankOutcome:
    scores: list[float] | None      # None 即降级
    mode: Literal["RERANK", "RRF_ONLY"]
    reason: str | None              # 见第 6 节降级矩阵

# modules/retrieval/service.py
@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    mode: Literal["RERANK", "RRF_ONLY"]
    degraded_reason: str | None
    rrf_candidates: int             # 去重融合后的候选数
    rerank_candidates: int          # 实际送入精排的条数
    evidence_count: int             # 阈值筛选后的条数
    elapsed_ms: float

@dataclass(frozen=True, slots=True)
class RetrievalOutcome:
    evidence: list[Evidence]
    trace: RetrievalTrace
```

> `RerankCall` 用 `Callable` 而非直接依赖 `RerankProvider`，是为了守住模块独立性
> （import-linter 禁止 `modules/retrieval` 导入 `modules/models`）。装配在 `app/container.py` 完成。

### 4.3 融合函数的签名变化

```python
DEFAULT_RRF_K = 60

def fuse_hits(hits: list[IndexHit], *, k: int = DEFAULT_RRF_K) -> list[tuple[SourceKey, float]]:
    ...
```

- 只把 `60` 换成 `k`，排序、去重、`len(seen)` 计名次的逻辑一字不动。
- `k` 必须 ≥ 1，否则抛 `ValueError`。
- 返回类型不变，现有调用方与测试零改动。

---

## 5. 参数配置

全部落 `Settings`，可通过环境变量或 `.env` 覆盖；`top_k` 与精排阈值支持工作区级覆盖。

| 环境变量 | 默认 | 作用 | 备注 |
| --- | --- | --- | --- |
| `RETRIEVAL_RRF_K` | `60` | RRF 平滑常数，分子为 `1/(k+rank)` | 越小头部越尖；业界常用 60 |
| `RETRIEVAL_CANDIDATE_POOL` | `30` | 去重融合后进入原文读取的候选数 | 装配时取 `max(pool, top_k)` |
| `RETRIEVAL_RERANK_TOP_N` | `20` | 送入 Reranker 的条数上限 | 装配时取 `max(top_n, top_k)`，保证精排后仍能凑满 `top_k` |
| `RETRIEVAL_RERANK_TIMEOUT_MS` | `3000` | 检索链路给精排的总预算 | 与 `RERANK_TIMEOUT_MS` 取**较小值**生效，避免「配了 30 秒实际只有 3 秒」 |
| `RETRIEVAL_MIN_SCORE` | `0.0` | **精排模式**的绝对证据阈值，量纲 0~1 | 默认 0 表示不筛，保持现有行为 |
| `RETRIEVAL_RERANK_RELATIVE_FLOOR` | `0.0` | **精排模式**的相对下限，占本次 top1 的比例 | 0 表示不启用；0.5~0.7 为常用区间 |
| `RETRIEVAL_RRF_MIN_SCORE` | `0.0` | **降级模式**的证据阈值，量纲 `1/(k+rank)` | 默认 0 表示不筛 |

### 5.1 为什么必须两套阈值

两种分数的量纲完全不同，同一行 `score >= x` 无法同时适用：

| 情形 | RRF 分数（k=60） |
| --- | --- |
| 只在向量路排第 1 | `1/61 ≈ 0.0164` |
| 两路都排第 1 | `2/61 ≈ 0.0328` |
| 只在向量路排第 50 | `1/110 ≈ 0.0091` |

RRF 分数永远落在 **0.009 ~ 0.033** 这个窄带内，它衡量的是「排得靠不靠前」，
与语义相关度无关。而 Reranker 输出的是 0~1 的相关度（bge-reranker 相关约 0.4~0.9，
不相关约 0.01~0.1）。

若只用一个 0~1 阈值（例如 0.5）：

- 精排模式 → 正常筛掉不相关证据；
- 降级模式 → 所有分数最大仅 0.0328，**全部被筛掉，检索返回空列表**。

因此按模式分别取值：精排用 `RETRIEVAL_MIN_SCORE`，降级用 `RETRIEVAL_RRF_MIN_SCORE`。
两者默认都是 0，等价于「不过滤」，不会改变现有召回结果；需要收紧时按模式单独调。

### 5.2 精排为什么还需要相对阈值

官方对 rerank 分数的说明是 `Scores are relative to the current request and cannot be
compared across requests`。同一批候选里，简单问题可能整体打到 0.9，难题可能整体只有 0.2，
固定一个 `RETRIEVAL_MIN_SCORE=0.3` 会在难题上误杀、在简单题上漏杀。

因此精排模式额外支持一层相对下限：

```text
threshold = max(RETRIEVAL_MIN_SCORE, RETRIEVAL_RERANK_RELATIVE_FLOOR × top1_score)
```

- `RETRIEVAL_RERANK_RELATIVE_FLOOR=0`（默认）时不启用，行为与只有绝对阈值完全一致。
- 设为 0.5~0.7 时只保留分数不低于 top1 一半到七成的证据，不受问题难度整体漂移影响。
- 相对下限**只作用于精排模式**。降级时仍用 `RETRIEVAL_RRF_MIN_SCORE`：RRF 分数由名次决定，
  top1 恒为最大值，相对化没有意义。

### 5.3 Rerank 供应商接入

`RerankProvider` 支持三类 provider，差别只在端点路径：

| provider | 端点路径 | 适用 |
| --- | --- | --- |
| `dashscope` / `bailian` / `aliyun` | `/reranks`（复数） | 百炼 OpenAI 兼容接口，`BASE_URL` 填到 `/compatible-api/v1` |
| `openai_compatible` / `openai` / `cohere` / `jina` | `/rerank`（单数） | vLLM、TEI、Jina、Cohere |
| `mock` | — | 确定性打分，离线联调与测试 |

- 已含 `/rerank` 或 `/reranks` 结尾的完整地址原样使用，不重复拼接。
- 百炼原生端点 `/api/v1/services/rerank/text-rerank/text-rerank` 明确拒绝并提示改用兼容接口，
  因为它的请求体是 `input.{query,documents}` 包裹，与标准格式不同。
- **模型名**：`gte-rerank-v2` 已于 2026-05-30 下线，应使用 `qwen3-rerank`。
- 百炼用户的 `RERANK_API_KEY` 留空时，依次回退 `EMBEDDING_API_KEY` → `DASHSCOPE_API_KEY`，
  只需配 `PROVIDER` / `BASE_URL` / `MODEL` 三项（百炼的 Key 是账号级的，各类模型共用一把）。

---

## 6. 降级处理

### 6.1 判定顺序

```mermaid
flowchart TD
    A[拿到候选文本] --> B{候选为空?}
    B -->|是| Z0[RRF_ONLY / NO_CANDIDATES]
    B -->|否| C{RERANK 已配置?}
    C -->|否| Z1[RRF_ONLY / NOT_CONFIGURED]
    C -->|是| D{在预算内返回?}
    D -->|否| Z2[RRF_ONLY / TIMEOUT]
    D -->|是| E{HTTP 2xx 且 JSON 可解析?}
    E -->|否| Z3[RRF_ONLY / ERROR]
    E -->|是| F{条数一致且分数均为有限值?}
    F -->|否| Z4[RRF_ONLY / INVALID_RESPONSE]
    F -->|是| G[RERANK 生效]
```

### 6.2 矩阵

| 情形 | 检测点 | 结果 | `degraded_reason` |
| --- | --- | --- | --- |
| 候选池为空 | `service` 分组前 | 直接返回空证据 | `NO_CANDIDATES` |
| RERANK 未配置（DB 无 ACTIVE 且 `.env` 为空） | `RerankProvider` 返回 `None` | 跳过精排，用 RRF 顺序 | `NOT_CONFIGURED` |
| 超过 `RETRIEVAL_RERANK_TIMEOUT_MS` 或预算 deadline | `asyncio.wait_for` | 保留 RRF 顺序 | `TIMEOUT` |
| 连接错误 / 非 2xx / JSON 解析失败 / 非预期结构 | `except Exception` | 保留 RRF 顺序，记日志 | `ERROR` |
| 返回条数 ≠ 入参条数，或含 `NaN` / `inf` | 返回值校验 | 整批丢弃 | `INVALID_RESPONSE` |
| 授权范围为空 / 无 READ 权限 / 空查询 | `service` 入口 | 返回空证据 | `NO_SCOPE` |

**硬约束**：

- 降级是**静默**的，任何情况下都不向调用方抛异常，检索必须返回可用结果。
- `asyncio.CancelledError` 必须原样向上抛，不能被降级逻辑吞掉（用户取消要能中断）。
- 降级只影响排序与分数，**不影响授权过滤与二次鉴权**；被撤权或已删除的片段仍然读不到。

---

## 7. 最终证据输出

### 7.1 Evidence（对外形状不变）

| 字段 | 精排模式 | 降级模式 |
| --- | --- | --- |
| `score` | Reranker 相关度（0~1） | RRF 融合分（`1/(k+rank)` 累加） |
| `rank` | 按精排结果重编号，从 1 连续 | 按 RRF 顺序重编号，从 1 连续 |

`ref / text / title / locator` 与现有语义完全一致，`qa` 模块的引用拼装逻辑无需改动。

### 7.2 HTTP 响应新增 `retrieval` 块

```json
{
  "query": "出差住宿标准是多少",
  "total": 2,
  "items": [
    {
      "ref": {"workspace_id": "…", "kb_id": "…", "document_id": "…",
              "version_id": "…", "chunk_id": "…"},
      "text": "…",
      "locator": {"kind": "SECTION", "section_path": ["差旅制度", "住宿"]},
      "title": "差旅制度",
      "score": 0.8213,
      "rank": 1
    }
  ],
  "retrieval": {
    "mode": "RERANK",
    "degraded_reason": null,
    "rrf_candidates": 12,
    "rerank_candidates": 12,
    "evidence_count": 2,
    "elapsed_ms": 183.4
  }
}
```

- 只在 `POST /api/v1/workspaces/{workspace_id}/retrieval/search` 返回。
- `POST /qa/ask` 的 `citations` 不含该块，`Evidence` 契约保持不变。
- 新增字段是向后兼容的；前端不解析也不影响。

---

## 8. 改动清单

| 文件 | 动作 | 说明 |
| --- | --- | --- |
| `modules/retrieval/fusion.py` | 改 | `fuse_hits` 增加 `k` 关键字参数，默认 60；逻辑不变 |
| `modules/retrieval/rerank.py` | **新增** | `RerankCall` 协议、`RerankOutcome`、`rerank_with_fallback` |
| `modules/retrieval/service.py` | 改 | 新增 `RetrievalTrace` / `RetrievalOutcome`；`search()` 承载完整链路；`hybrid_search()` 保留为返回 `.evidence` 的薄封装 |
| `modules/models/providers/rerank.py` | **新增** | `RerankProvider`：`get_runtime(RERANK)` → `httpx` 调 `/rerank` 或 `/reranks`；`provider=mock` 返回确定性分数 |
| `modules/models/adapters/model_config.py` | 改 | RERANK 的 `.env` 分支：`api_key` 留空时回退 `DASHSCOPE_API_KEY` |
| `settings.py` | 改 | 新增 5 个检索参数（`RETRIEVAL_MIN_SCORE` 复用已有字段，见第 5 节） |
| `.env.example` | 改 | 同步参数说明 |
| `app/container.py` | 改 | 装配 `RerankProvider`；新增 `authorized_search_with_trace()`；`authorized_search()` 变为薄封装 |
| `modules/retrieval/api.py` | 改 | `/search` 改调容器统一方法；`SearchResponse` 增加 `retrieval` 块；删除重复的装配闭包 |
| `modules/retrieval/tests/test_hybrid_rerank.py` | **新增** | 见第 10 节 |

**不改动**：`contracts/retrieval.py`、`contracts/models.py`、`modules/qa/api.py`、任何迁移文件。

兼容性说明：`RetrievalService.__init__` 新增参数全部为关键字参数且有默认值，
现有 `RetrievalService(embed_query, recall, read_excerpt)` 调用与测试不受影响。

---

## 9. 风险与已知限制

| 风险 | 说明 | 处置 |
| --- | --- | --- |
| 向量路无 ANN 索引 | `search_entries.embedding` 上没有 HNSW/IVFFlat，只有 B-tree 范围索引与 GIN。向量路是过滤后子集上的精确距离计算再排序，数据量上去后是瓶颈 | 本次不动；需要时单独加 HNSW 迁移并调 `hnsw.ef_search` |
| 原文读取次数上升 | 原实现读满 `top_k` 即停；引入精排后需读 `rerank_top_n` 条（默认 20），多约 10 次主键查询 | 用 `candidate_pool` 上限约束；若 P95 超标，改为先取 RRF 前 `top_k` 精排、再按需补读 |
| 降级时阈值无兜底 | `RETRIEVAL_RRF_MIN_SCORE` 默认 0，reranker 挂掉时证据质量没有任何分数门槛 | 文档标注；运维可通过环境变量收紧 |
| Rerank 分数标定因模型而异 | bge-reranker 的 0.3 与 Cohere 的 0.3 含义不同 | 阈值按工作区/模型单独标定，不跨模型复用 |
| 精排是串行阻塞点 | 一次检索多一次外部 HTTP 往返 | 3 秒硬超时；超时即降级，不拖垮检索 |

---

## 10. 测试计划

`modules/retrieval/tests/test_hybrid_rerank.py`

| 用例 | 断言 |
| --- | --- |
| 精排正常 | `score` 为精排分数，顺序按精排降序，`rank` 连续 |
| RERANK 未配置 | `mode=RRF_ONLY`、`reason=NOT_CONFIGURED`、顺序与 `fuse_hits` 一致 |
| 调用超时 | `reason=TIMEOUT`，结果与纯 RRF 一致 |
| 调用抛异常 | `reason=ERROR`，不向上抛 |
| 返回条数不符 / 含 NaN | `reason=INVALID_RESPONSE`，整批丢弃 |
| 精排阈值过滤 | 低于 `RETRIEVAL_MIN_SCORE` 的证据被剔除 |
| 降级阈值过滤 | 低于 `RETRIEVAL_RRF_MIN_SCORE` 的证据被剔除，验证与精排阈值互不影响 |
| 两路命中同一切片 | 结果只出现一次，分数为两路贡献之和 |
| 二次鉴权失败 | 该片段被跳过，不进入精排与输出 |
| `fuse_hits(k=1)` | 分数量级变化符合 `1/(1+rank)`，排序不变 |

回归：现有 `test_retrieval.py` 全部用例应保持通过（`hybrid_search` 签名与行为不变）。

---

## 11. 实现记录与取舍

已于 2026-12-03 按本文落地，另有四处实现层面的决定：

1. **`RerankCall` 首参用 `workspace_id` 而非 `AuthContext`**：检索模块只需工作区标识去取 Rerank 配置，不必依赖身份契约。
2. **`RETRIEVAL_MIN_SCORE` 默认保持 0**：不改变现有召回结果，需要收紧时再调，不给 0.3 的初值。
3. **向量路暂不加 HNSW 索引**：属独立任务，本次不牵动迁移与写入性能。
4. **`SearchRequest.top_k` 改为可省略**（默认 `None`）：省略时取工作区设置，与 `qa` 入口一致；原先固定 10 会绕过工作区配置。
5. **百炼走 OpenAI 兼容接口**：`provider=dashscope` 拼复数 `/reranks`，并支持 `RERANK_API_KEY` 回退 `DASHSCOPE_API_KEY`；不实现 DashScope 原生 rerank 协议。
6. **精排预算与 HTTP 超时取较小值**：`min(RETRIEVAL_RERANK_TIMEOUT_MS, RERANK_TIMEOUT_MS)`，改任一个都能生效，不会出现「配了 30 秒实际只有 3 秒」。
7. **精排阈值分绝对与相对两层**：绝对阈值默认 0，相对下限默认 0（不启用）；需要按 top1 比例收敛时设为 0.5~0.7。

验证：`pytest` 350 passed / 4 skipped，`lint-imports` 三项契约全部 KEPT。
