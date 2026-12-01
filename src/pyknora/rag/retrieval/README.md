# retrieval · 双路检索与索引写入

> 所属：C 域 rag · 负责人 C

## 1. 职责

- 双路召回：pgvector 余弦（语义）+ 关键词（Jieba 分词 + `tsvector` / GIN）。
- **召回前**限定当前租户、授权知识库与有效版本；融合、Rerank、硬阈值过滤。
- `IndexWritePort` 实现：供 B 在发布阶段写入双索引。

**不做：** 文档解析（B）、生成（`qa`）。

## 2. 接口规范

`RetrievalPort`：

```text
hybrid_search(scope: AuthorizedScope, query: str, top_k: int, budget: RunContext)
    -> RetrievalResult   # 候选证据 | 拒答(no_evidence) | 错误类别
```

`IndexWritePort`：

```text
write(workspace_id, kb_id, doc_id, version_id, chunks, vectors) -> IndexReceipt
delete(workspace_id, kb_id, doc_id, version_id) -> Ack
```

约定：

- 文档与查询使用**同一套 Jieba 规则**；向量使用余弦距离。
- `Evidence` 必须携带 `SourceRef`（文档、版本、`locator`、片段）。
- 融合后以租户 Rerank 评分执行硬阈值，评分口径按模型版本校准；阈值以下不进入生成。
- 空结果返回 `no_evidence` 而非异常；融合排序稳定，便于复现。

## 3. 依赖

- 索引表（DDL 见 `ddl.sql`），迁移 `0200–0299`；向量记录保存 `embedding_config_id` 与维度。
- 端口：`ModelConfigPort`（A）、`ContentReader`（B，可选补全元数据）。
- 契约：`contracts/qa.py`（`Evidence`）、`contracts/knowledge.py`（`SourceRef`）。

## 4. 技术栈

- PostgreSQL + pgvector（`vector`、HNSW/IVFFlat）；`to_tsvector` + GIN + 全文排名。
- Jieba 中文分词；SQLAlchemy Core 构造带作用域的查询。
- 测试：pytest + 临时 schema + 种子数据 + Fake 模型端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/retrieval/tests
```

- 作用域过滤：跨租户、跨知识库、未发布/已失效版本均不返回。
- 融合去重：同一 `SourceRef` 只保留最高分。
- 阈值：低于阈值为 `no_evidence`；边界值可复现。
- 索引写入：重复写入幂等；`delete` 后查询为空。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D09 | 向量检索与作用域 |
| D10 | 关键词检索与 GIN |
| D11 | 融合、去重、硬阈值 |
| D12 | `IndexWritePort` 与 B 联调 |

## 7. 验收标准

- s05 检索部分通过：Recall@K 达到评测门槛；混合检索 P95 < 1s（10 万 Chunk）。
- 任意查询不跨租户/知识库/未发布版本。
- 索引写入失败不影响已发布版本；删除后不可检索。
- 窄权限范围场景（小知识库、高过滤选择性）有专项用例。
