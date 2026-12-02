# ingestion · 入库流水线

> 所属：B 域 knowledge · 负责人 B · 依据 01 §5、§6；02 §3

## 1. 职责

- 单次入库尝试的编排：类型校验 → 解析 → 云 OCR → 多模态降级 → 二次审核 → 切片 → 双索引 → 原子发布。
- 解析器：PDF（PDFium 文本层 + 渲染待识别页）、DOCX（`python-docx`，章节路径）、TXT/MD（行号/段落）、HTML/网页（Trafilatura）。
- 幂等与恢复：业务记录与任务同事务；按租户+版本串行；`AttemptRef` + 条件更新约束发布。
- Worker 任务定义、阶段推进、并发额度与有界重试。

**不做：** 质量规则（D）、检索（C）、文档元数据 API（`documents`）。

## 2. 接口规范

**任务：**

- `INGEST_FILE(JobPayloadV1)`；`FETCH_URL(JobPayloadV1)`；清理类 `CLEANUP_*`。
- 领取时认领 `AttemptRef`（`workspace_id`、`job_id`、`attempt_id`、`attempt_no`、`target_id`）。

**阶段（`IngestStage`）：** `QUEUED → FETCH → PARSE → OCR → OCR_REVIEW → VISION → VISION_REVIEW → CHUNK → EMBED → INDEX → PUBLISH → CLEANUP → DONE`；失败保留发生阶段。

**内部端口：**

- `PageQualityPort.review_ocr(page, candidate, policy)` / `review_vision(page, candidate, policy)`
- `VisionPort.recognize(ctx, page, budget)`
- `ModelProviderPort.embed_texts(ctx, texts)`
- `IndexWritePort.upsert_pending(attempt, entries, tx)` / `delete_version(ref, tx)`

**发布规则：**

- 只有向量与关键词双索引就绪，B 才以条件更新切换 `active_version_id`。
- 每页至多一轮多模态降级；整份文档需有可参考内容且应有内容页均通过审核。
- 失败时保留旧版服务；新版标记 `FAILED` 并记录页码与原因。

## 3. 依赖

- 表：`ingestion_jobs`、`ingestion_attempts`、`document_chunks`、`page_quality_records`、`document_versions`。
- 端口：`PageQualityPort`、`VisionPort`（D）、`ModelProviderPort`（C）、`IndexWritePort`（C）、`ModelConfigPort`（A）。
- 共享：`shared/storage`、`shared/observability`。

## 4. 技术栈

- 解析：`pypdfium2`（PDF）、`python-docx`、Trafilatura、标准库。
- OCR：独立 HTTP 适配器（超时、限流、鉴权错误分类、页码映射）。
- 队列：Procrastinate，与业务写入共享 PostgreSQL 事务；解析/OCR/多模态/清理分别设并发额度；指数退避 + 有界重试。
- 分词：Jieba。
- 测试：pytest + `mocks/ocr|vision|embeddings` + 样例 + Fake 端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/ingestion
```

- `parsers/tests`：损坏/空文件、类型不符、PDF 页码、DOCX 章节、TXT 行号、HTML 正文。
- `ocr/tests`：直通、超时、失败分类、页码映射。
- `tests/`：双索引就绪才发布；索引失败不切换；重试幂等；`FALLBACK`/`SKIP_BLANK`/`REJECT` 接入；过期尝试不发布。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 解析器与类型检测 |
| 阶段 2 | 云 OCR 与错误分类 |
| 阶段 2 | 切片 + 双索引 + 发布 |
| 阶段 2 | 幂等、恢复与重试 |
| 阶段 3 起 | 接入 D 的质量端口，点亮 s03 |

## 7. 验收标准

- s02 发布链路、s03 降级与复核通过。
- 任一索引未就绪不切换 `active_version_id`。
- 失败重试不产生重复切片；过期尝试被终止。
- 每个切片可回溯 `SourceRef`，引用预览可用。
- 解析器对损坏文件返回稳定 `FailureView`，不崩溃 Worker。
