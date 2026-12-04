# retrieval · M5 混合检索、代次与索引迁移

## 职责

- 双路召回：pgvector 余弦 + 关键词 `tsvector`/GIN，RRF 融合；`mode=hybrid|vector`；
  工作区阈值 `min_score` / `rrf_min_score`；精排可降级。
- 来源定位：`Evidence` 带 `SourceRef` / `SourceLocator`；引用正文只经 `ContentReader`
  二次鉴权读取，并支持 `quote_hash` 复核。
- 索引写入：`adapters/index_write.py` 实现 `IndexWritePort`（`(generation, version, chunk)`
  冲突更新，稳定键幂等）。
- 索引代次：G1 初始化、G2 构建、四维校验、原子激活/回滚；换 Embedding 配置的迁移
  （`embedding_migrations`、`MIGRATE_EMBEDDING` 后台任务、补跑）在本模块。
- 删除清理：`IndexCleanupPort` 按文档/库分批删索引条目（带软删守卫）。

## 对外

- 契约：`contracts/retrieval.py`（`SearchEntry` / `Evidence` / `CitationView`、
  `IndexWritePort` / `IndexCleanupPort` / `GenerationPort`、`EmbeddingMigrationView`）。
- 路由：`/workspaces/{w}/retrieval/*`：search、excerpts、settings、generations
  （init-g1 / build / validate / activate / rollback）、embedding-migrations。
- 写入方是 ingestion（发布阶段）；查询方是 qa。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/retrieval
```

真实 PG：`integration-tests/scenarios/s04_qa_trust/`、`s06_embedding_migration/`。
