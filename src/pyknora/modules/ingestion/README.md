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