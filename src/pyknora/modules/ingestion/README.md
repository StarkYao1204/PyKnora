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
- `JobControl` / `SourceBytes` / `GenerationResolver` 的 Postgres 实现、
  版本判定与发布，仍是后续工作；装配里保留注入位但不调用。
