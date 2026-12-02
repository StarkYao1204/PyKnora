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

`GenerationBuildService` 负责创建 `BUILDING` 代次和写入准备好的批次。
外部解析与向量化在批次写入事务之外完成。批次失败时回滚该批次，调用方提交返回的
`FAILED` 状态。写入前发生的失败通过 `fail_build` 在独立事务记录。
只有 `ACTIVE` 代次参与在线检索。

`GenerationValidationService.validate` 使用来源快照中的预期切片和预计算样本，检查数量、
范围、引用与双路召回。样本查询固定到候选代次。已有内容需要至少一个可核对的样本，空库可验证零条目。
校验返回当前的报告。激活前仍需在切换事务中确认构建和文档版本没有变化。

`GenerationActivationService.activate` 在发布方锁住生效版本范围后，重新校验候选代次，并在
同一事务把原在线代次置为 `RETIRED`、候选代次置为 `ACTIVE`。原代次索引保留供业务回滚。
发布范围锁由知识资产模块接入。不同 Embedding 配置的激活还需要同步切换在线模型配置。

`rollback` 使用同一个切换事务，只接受同库内曾经生效的退役代次。校验和查询继续使用当前
生效文档版本，已失效版本的历史索引不会被恢复为可见结果。如果旧代次缺少当前应检索的切片，
回滚失败并保留当前代次。激活与回滚都在同一事务向 `generation_migrations` 写入迁移记录。

**回滚安全红线**：回滚后检索/引用仍受当前删除状态与权限矩阵约束，
旧索引不得暴露已删除/已撤权内容（hybrid_search 过滤始终基于当前 ActiveScope）。

### 表结构草案（M0，定稿落 models.py + 迁移 02xx 在 M1）

> 跨模块只存 ID，不做外键（ADR-0003）。字段名为草案，最终以代码契约与迁移为准。

| 表 | 关键列 | 约束 |
| --- | --- | --- |
| `index_generations` | id, kb_id, workspace_id, config_fingerprint(JSON), fingerprint_sha256, status(GenerationStatus), created_at, activated_at | 禁止覆盖在线代次；保留旧代次供回滚 |
| `generation_migrations` | migration_id, workspace_id, kb_id, from_generation_id, to_generation_id, from_fingerprint, to_fingerprint, started_at, finished_at, processed_documents, validation(JSON), operator_id, rollback_reason | 激活与回滚记录，与切换同事务提交 |
| `search_entries`（扩展） | 现有列 + generation_id | 唯一键 (generation_id, version_id, chunk_id) |
