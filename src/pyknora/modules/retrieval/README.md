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

## 索引代次与迁移（M0 契约定稿，C 线 M1 实现）

契约已补：`contracts/retrieval.py` 新增 ConfigFingerprint / GenerationRef /
GenerationView / ValidationReport / MigrationLogEntry 与 GenerationPort
（start_build / validate / activate / rollback）；IndexWritePort.upsert_pending
增加 `generation_id` 参数。A 保证同一切片重试时 `chunk_id` 稳定，C 使用
`(generation_id, version_id, chunk_id)` 去重。旧数据在初始化生效代次之前继续按原键保存和检索。
由调用方在同一事务中使用 `repository.initialize_g1` 提交真实的配置指纹。初始化会把
该库配置匹配的旧索引归入 G1。发现不匹配的 Embedding 配置时保持现状并返回错误。

**回滚安全红线**：回滚后检索/引用仍受当前删除状态与权限矩阵约束，
旧索引不得暴露已删除/已撤权内容（hybrid_search 过滤始终基于当前 ActiveScope）。

### 表结构草案（M0，定稿落 models.py + 迁移 02xx 在 M1）

> 跨模块只存 ID，不做外键（ADR-0003）。字段名为草案，最终以代码契约与迁移为准。

| 表 | 关键列 | 约束 |
| --- | --- | --- |
| `index_generations` | id, kb_id, workspace_id, config_fingerprint(JSON), fingerprint_sha256, status(GenerationStatus), created_at, activated_at | 禁止覆盖在线代次；保留旧代次供回滚 |
| `generation_migrations` | id, kb_id, from_generation_id, to_generation_id, from_fingerprint, to_fingerprint, started_at, finished_at, processed_documents, validation(JSON), operator_id, rollback_reason | 完整迁移日志 |
| `search_entries`（扩展） | 现有列 + generation_id | 唯一键 (generation_id, version_id, chunk_id) |
