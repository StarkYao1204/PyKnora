# retrieval · M5 混合检索与来源定位

> 对应系统架构 M5 / PRD FR-006（向量 + 关键词混合检索、重排、来源定位）。

## 职责

- 索引写入：`adapters/index_write.py` 实现 `IndexWritePort`
  （upsert_pending / delete_version，稳定键幂等覆盖）。
- 双路检索：vector / keyword / fusion / repository / service
  （授权范围与 active_version 前置过滤）。
- `adapters/retrieval.py` 组装检索端口；`ddl.sql` 为检索表 DDL 参考
  （正式迁移为 `migrations/versions/0200_search_entries.py`，pgvector）。
- 索引迁移（换 Embedding 配置）将落在本模块（`migrate plan/apply/verify`，待实现）。

## 对外

- 契约：`contracts/retrieval.py`（SearchEntry / Evidence、IndexWritePort / RetrievalPort）。
- 写入方是 knowledge/ingestion（发布阶段调用）；查询方是 qa（问答检索）。

## 测试

```powershell
uv run pytest src/pyknora/modules/retrieval
```
