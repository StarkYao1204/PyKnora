# retrieval · 混合检索、索引代次、迁移与重建

## 职责

**检索**（`service.py`、`adapters/retrieval.py`）

- 问题向量化后，向量（pgvector 余弦）与关键词（`tsvector` / GIN，Jieba 分词）两路在同一条 SQL 里召回，保证使用相同的发布快照。
- SQL 层强制限定授权范围、当前用户的生效版本集合与生效代次；他人的文档不进入召回。
- `RetrievalService`：按切片去重并用加权 RRF 融合 → 读取候选原文（逐条二次鉴权）→ 可选 Rerank 精排（超时或出错自动降级为纯 RRF）→ 按该模式的阈值筛选 → 截断并重编号。可选查询改写，失败回退原查询。

**索引写入**（`index_writer.py`、`adapters/index_write.py`）

- `upsert_entries` 以 `(generation_id, version_id, chunk_id)` 为冲突键幂等写入，写入前校验批次属于同一文档版本与 Embedding 配置。
- 条目没有全部写入时区分原因：代次刚被切换 → 可重试；Embedding 配置对不上 → `MODEL_MIGRATION_REQUIRED`。
- 按文档或整库分批删除索引条目，带「目标已软删」守卫。

**索引代次**

- `repository.py`：`ensure_active_generation` 保证知识库有生效代次（首次上传时自动创建，并发下由部分唯一索引仲裁）；已退役代次的切片正文仍保留，`indexed_chunk_ids` 用于把「待重嵌入的范围」限定在当前生效代次实际索引的切片。
- `generation_build.py`：创建候选代次、分批写入、标记失败；`close_orphan_plan` 关闭「任务已结束但计划仍挂在运行中」的孤儿计划。
- `generation_validation.py` / `generation_snapshot.py`：四项校验（数量、隔离、引用完整性、样本检索）。
- `generation_activation.py`：加锁后原子切换代次，Embedding 配置在同一事务切换；支持回滚到曾生效的代次。

**Embedding 迁移**（`migration.py`）

- 按知识库把生效切片用目标配置重新嵌入到候选代次。同一目标重复发起：运行中幂等返回、已完成则复用候选代次补跑、失败则新建。
- 完成后计划到 `READY`，需要在页面上校验并激活才生效。

**全量重建**（`index_rebuild.py`）

- 切片参数变化后，重新解析、切片、嵌入全部生效文档并写入候选代次，完成后自动激活。
- 重建期间知识库照常上传：每轮处理完后复核，切换前在锁内确认候选代次覆盖全部生效版本，没覆盖的再补一轮（至多 5 轮）；途中被删除或更新了生效版本的文档直接跳过。

**检索参数**（`settings_service.py`）

- 工作区级的查询期参数（保存即生效）与索引期参数（需重建），存 `retrieval_settings`；`rebuild_required` 指出索引期参数是否与当前生效代次一致。

## 对外

- 类型与端口：`contracts/retrieval.py`。
- 路由（`/api/v1/workspaces/{w}/retrieval`）：

| 路径 | 说明 |
| --- | --- |
| `POST /search` | 授权混合检索 |
| `POST /excerpts` | 引用原文的实时二次鉴权读取 |
| `GET`、`PUT /settings` | 检索参数（`PUT` 需管理员） |
| `GET /knowledge-bases/{kb_id}/generations`；`POST .../generations/init-g1`、`.../generations/build` | 代次列表 / 初始化 / 创建候选代次 |
| `POST /generations/{generation_id}/validate`、`/activate`、`/rollback` | 校验 / 激活 / 回滚（管理员） |
| `POST /knowledge-bases/{kb_id}/embedding-migrations`；`GET /embedding-migrations/{plan_id}` | 发起 Embedding 迁移 / 查询进度 |
| `POST /index-rebuilds`；`GET /index-rebuilds/{plan_id}` | 发起全量重建 / 查询进度 |

索引的写入方是入库流水线与重建任务，查询方是检索接口与问答。

## 测试

```powershell
uv run pytest src/pyknora/modules/retrieval
```

真实 PostgreSQL 见 `integration-tests/scenarios/s04_qa_trust/`、`s06_embedding_migration/`、`s10_index_rebuild/`。
