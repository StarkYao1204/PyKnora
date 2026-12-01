# retrieval · 双路检索与索引写入

> 所属：C 域 rag · 负责人 C · 依据 01 §5、02 §4

## 1. 职责

- 双路召回：pgvector 余弦 + Jieba/`tsvector`/GIN。
- **前置**限定 `workspace_id`、授权知识库、`active_version_id` 有效集合。
- 融合、调用租户 Rerank、按模型版本硬阈值过滤。
- `IndexWritePort` 实现，供 B 在发布阶段写入/清理。

**不做：** 文档解析（B）、生成（`qa`）。

## 2. 接口规范

```text
RetrievalPort.hybrid_search(scope: ActiveScope, query: str, budget: ExecutionBudget)
    -> Evidence[]
```

```text
IndexWritePort.upsert_pending(attempt: AttemptRef, entries: SearchEntry[], tx, migration_plan?)
IndexWritePort.delete_version(ref: VersionRef, tx)
```

约定：

- 索引键 `(workspace_id, version_id, chunk_id, embedding_config_id)`；维度与配置过滤先于距离计算。
- 文档与查询使用同一套 Jieba 规则。
- `Evidence = {SourceRef, text, locator, title, score, rank}`；`rank` 从 1 起。
- 融合后按 Rerank 分数执行硬阈值；无候选返回空（上层触发拒答）。
- 写入检查 `AttemptRef` 有效性，以稳定键覆盖，可重复执行。

## 3. 依赖

- 表：`search_entries`（迁移 `0200–0299`；DDL 见 `ddl.sql`）。
- 端口：`ContentReader.active_scope`（B）、`ModelConfigPort`（A）、`ModelProviderPort`（本域）。
- 契约：`contracts/qa.py`（`SearchEntry`、`Evidence`）、`contracts/knowledge.py`（`SourceRef`、`ActiveScope`）。

## 4. 技术栈

- PostgreSQL + pgvector（`vector`、HNSW/IVFFlat）；`tsvector` + GIN。
- Jieba；SQLAlchemy Core 构造带作用域的查询；双路尽量同快照。
- 测试：pytest + 临时 schema + 种子 + Fake 模型端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/rag/retrieval/tests
```

- 作用域过滤：跨租户、跨库、未发布/失效版本不返回。
- 融合去重：同一 `SourceRef` 只保留最高分。
- 阈值：低于阈值返回空；边界可复现。
- 写入：重复写入幂等；`delete_version` 后查询为空；过期尝试写入被拒。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 向量检索与作用域 |
| 阶段 2 | 关键词检索与 GIN |
| 阶段 2 | 融合、去重、硬阈值 |
| 阶段 2 | `IndexWritePort` 与 B 联调 |

## 7. 验收标准

- s05 检索部分：Recall@K 达门槛；10 万 Chunk 混合检索 P95 < 1s。
- 不跨租户/库/未发布版本。
- 索引写入失败不影响已发布版本；删除后不可检索。
- 窄权限范围（小库、高选择性）有专项用例。
