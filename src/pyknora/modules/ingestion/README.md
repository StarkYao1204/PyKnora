# ingestion · M4 上传受理与入库流水线

## 职责

- **上传**：后缀与大小校验、哈希与版本判定（201 新任务 / 200 幂等命中）、
  原文字节与任务行同事务落库、投递队列（失败 503 并置任务失败）。
- **解析**：TXT/MD/PDF/DOCX/HTML；图片（png/jpg/bmp/tiff/webp）。
  PDF 逐页取文字层，不足阈值时渲染 PNG 走「本地 RapidOCR → 多模态」；
  逐页记录来源并上报 `OCR / OCR_REVIEW / VISION / VISION_REVIEW` 阶段。
- **流水线**：两段短事务；慢活在事务外；阶段心跳；瞬时错误退避重试（最多 3 次）、
  卡死巡检、手动重试；旧任务覆盖保护；切片正文落 `document_chunks`。
- **清理**：`CLEANUP_DOCUMENT / CLEANUP_KB` 分批删索引条目、切片与原件
  （带「目标已软删」守卫，重复执行幂等）。
- **任务表**：`ingest_jobs` / `job_attempts` 同时承载入库、清理与索引迁移任务的状态。

## 对外

- 契约：`contracts/ingestion.py`（`ParsedContent` / `TextChunk` / `ChunkPolicy` /
  识别端口 / `DocumentParser`）、`contracts/knowledge.py`（`JobPayloadV1` / `AttemptRef`）。
- 路由：`POST .../documents/upload`、`GET .../ingestion-jobs/{id}`、
  `POST .../ingestion-jobs/{id}/retry`。
- Worker 任务经 `tasks.py` 的 `TASK_HANDLERS` 自动发现（见 `src/pyknora/worker/README.md`）。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/ingestion
```

真实 PG/Celery：`integration-tests/scenarios/s02_ingest_pipeline/`、`s03_queue_chain/`、
`s05_cleanup/`、`s07_recognition/`。
