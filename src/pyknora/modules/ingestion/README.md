# ingestion · M4 合规采集与解析入库

> 对应系统架构 M4 / PRD FR-004/005（多格式上传解析、OCR 与多模态降级、
> 质量复核、单 URL 合规导入）。

**待开工（A 线）。** 契约已于 M0 定稿：`contracts/ingestion.py`
（ParsedContent / TextChunk / ChunkPolicy；端口 DocumentParser / Chunker；
遗留 PageQualityPort / VisionPort 占位保留，本期不做）。任务载荷与尝试引用
（JobPayloadV1 / AttemptRef）在 `contracts/knowledge.py`，模块层组装跨模块调用。

开工时在本目录内组织：TXT/MD 解析切片（主测链路）、入库流水线与发布、
Worker 任务（`tasks.py`，Worker 入口约定见 `src/pyknora/worker/README.md`）；
PDF/DOCX/HTML、OCR 与降级识别、URL 合规导入为后续阶段（锚点字段已预留）。

## 表结构草案（M0，定稿落 models.py + 迁移 03xx 在 M1）

> 跨模块只存 ID，不做外键（ADR-0003）。字段名为草案，最终以代码契约与迁移为准。

| 表 | 关键列 | 约束 |
| --- | --- | --- |
| `ingest_jobs` | id, workspace_id, kb_id, job_type(JobType), status(JobStatus), idempotency_key, payload(JSON JobPayloadV1), target_id, created_at | idempotency_key 唯一防重复投递 |
| `job_attempts` | id, job_id, attempt_no, attempt_id, status, started_at, finished_at, failure(JSON) | unique(job_id, attempt_no)；条件更新防过期发布 |

## 装配入口

`assembly.py` 的 `build_ingest_deps(payload, raw, ...)` 把 9 个零件装成 `TaskDeps`，
返回 `IngestAssembly`；`await assembly.run(payload)` 经 Worker 的 `collect_handlers()`
自动发现处理器，跑完 领取 → 解析 → 切片 → 嵌入 → 写索引。单测见
`tests/test_assembly.py`（端到端、幂等、失效门禁、注入覆盖）。

边界：

- 默认用 devtools 的确定性 Fake 加本模块内存实现，**不连 PG、不接队列、不建表**。
- 每个零件都可注入覆盖；生产把 Fake 换成真实 adapter 即可，不用改
  `tasks.py` / `service.py`。装配入口**没有**装进 `app/container.py`（共享文件）。
- **默认分词是占位**，生产必须注入 retrieval 侧同一套 `tokenize`，否则关键词召回失效。
- `AuthContextEmbeddingAdapter` 只处理契约 `embed_texts(AuthContext)` 与 devtools Fake
  （实际读 `ctx.auth.workspace_id`）的签名不一致，models 线统一签名后即可删除。
- 本节是 **Fake 装配**，没有纳入 `app/container.py`；真实 Postgres 链路见下一节。
- 版本判定（去重优化）仍留注入位不调用，两节都一样。

## 真实 Postgres 装配（M2）

`app/ingest_runtime.py` 的 `IngestionRuntime` 由 `Container.ingestion` 持有，
`await container.ingestion.run(payload)` 走完整真实链路。它是装配层，因此是唯一
同时 import 各方实现的地方；A 模块内部仍只依赖 `contracts`。

- **A 自己的 adapter**（`postgres.py`，纯 SQL + 同一条 `AsyncConnection`，都不 commit）：
  `PostgresJobControl`（条件领取/阶段/终结/失败补记）、`PostgresSourceBytes`、
  `PostgresGenerationResolver`（只读 C 的生效代次）、`assert_current_attempt`
  （写索引前的失效门禁）、`PostgresPublisher`（切 `documents.active_version_id`）。
- **跨模块实现由装配层注入**：`EmbeddingProvider` + `ModelConfigAdapter`（读库里
  生效的 Mock 配置）、`PostgresIndexWriter`、`tokenize_keywords`（检索侧同一套分词）。
- **迁移 `0202`**：建 `ingest_jobs` / `job_attempts` / `source_blobs`。B 的
  `sources` 表只有 locator 没有原文内容，故 A 另存原文字节。`0202` 同时是 merge
  revision（`down_revision=("0100","0201")`），把之前遗留的双 head 合成单头。
- **事务**：一个 `session_scope` 贯穿全流程；发布/写入失败时整批回滚，再用独立事务
  UPSERT 一条 FAILED 尝试（主事务回滚会把 claim 插入的尝试行也撤掉，只 UPDATE 会丢状态）。
- **任务编排**：`tasks.py` 在 INDEX 之后上报 `PUBLISH` 并调 `PublishPort`；
  不注入 publisher 时只上报阶段、跳过切换，供 Fake 装配使用。
- **前置数据**：生效的 `model_configs`（provider=mock、已探测维度）、该库
  `ACTIVE` 的 `index_generations`（`config_fingerprint.embedding_config_id` 与配置一致）、
  `ingest_jobs`（QUEUED）、`source_blobs` 原文，以及未被删除的库/文档/版本。
- **版本判定仍未接**：`JobPayloadV1` 缺 `document_name` / `content_sha256`，
  去重只是优化，不挡主链；需要时由 B 在入队补齐或按 `version_id` 查 `sources`。

集成测试（默认跳过，需真库）：

```bash
docker compose -f docker/docker-compose.test.yml up -d
uv run alembic upgrade head
PYKNORA_PG_INTEGRATION=1 uv run pytest integration-tests/scenarios/s02_ingest_pipeline -q
```
