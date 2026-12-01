# ingestion · 入库流水线

> 所属：B 域 knowledge · 负责人 B

## 1. 职责

- 单次入库尝试的编排：类型校验 → 解析 → 云 OCR → 多模态降级 → 二次审核 → 切片 → 双索引 → 原子发布。
- 解析器：PDF（PDFium 按页文本 + 渲染待识别页）、DOCX（`python-docx`，标题路径）、TXT/MD（行号/段落锚点）、HTML/网页（Trafilatura 正文清洗）、真实类型检测。
- 幂等与恢复：业务记录与任务同事务；按租户+版本串行；尝试号与条件更新约束发布。
- Worker 任务定义、并发额度与有界重试。

**不做：** 质量阈值策略（D）、检索查询（C）、文档元数据 API（`documents`）。

## 2. 接口规范

**任务（`worker_tasks.py`）：**

- `knowledge.ingest_document(JobPayloadV1)`：幂等键 `(version_id, attempt_id)`。
- `knowledge.rebuild_index(workspace_id, kb_id, doc_id, version_id)`：覆盖/删除后的索引维护。

**内部端口：**

- `PageQualityPort.decide(page)` → `pass` / `fallback` / `skip_blank` / `reject`
- `VisionPort.transcribe(page)` → 结构化转录候选
- `IndexWritePort.write(chunks, vectors)` / `delete(...)` → 双索引

**切片约束：** 每片带 `SourceRef`（`doc_id`、`version_id`、`locator`），`locator` 为页号 / 章节路径 / 行号区间；`(version_id, ordinal)` 唯一。

**发布规则：** 只有向量与关键词索引都确认就绪，事务才提交新版完成并切换 `active_version_id`；旧版自切换起不可检索、不可预览；切换后登记旧版清理任务。

## 3. 依赖

- 表：`ingestion_jobs`（尝试、识别路径、错误分类、耗时）、`document_chunks`。
- 端口：`PageQualityPort`、`VisionPort`（D）、`IndexWritePort`（C）、`ModelConfigPort`（A）。
- 共享：`shared/storage`、`shared/observability`。

## 4. 技术栈

- 解析：`pypdfium2`（PDF 文本与页面渲染）、`python-docx`、Trafilatura、标准库。
- OCR：独立 HTTP 适配器（超时、限流、鉴权错误分类、页码映射）。
- 队列：Procrastinate，与业务写入共享 PostgreSQL 事务；解析/OCR/多模态/清理分别设并发额度；指数退避 + 有界重试。
- 分词：Jieba（与查询共用规则）。
- 测试：pytest + `mocks/ocr|vision` + `test-fixtures/documents` + Fake 端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/ingestion
```

- `parsers/tests`：损坏/空文件、真实类型不符、PDF 页码、DOCX 标题路径、TXT 行号、HTML 正文清洗。
- `ocr/tests`：直通、超时、失败分类、页码映射。
- `tests/`：双索引就绪才发布；索引失败不切换；重试幂等且清理未发布中间数据；`fallback`/`skip_blank`/`reject` 接入；过期尝试不得发布。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D08 | 解析器与类型检测 |
| D09 | OCR 客户端与错误分类 |
| D10 | 切片 + 双索引写入 + 发布 |
| D11 | 幂等、恢复与重试 |
| D12+ | 接入 D 的质量端口，点亮 s03 |

## 7. 验收标准

- s02 发布链路、s03 降级与复核通过。
- 任一索引未就绪不切换 `active_version_id`；失败保留旧版服务。
- 失败重试不产生重复切片；过期任务尝试被终止。
- 每个切片可回溯 `SourceRef`，引用预览可用。
- 解析器对损坏文件返回稳定错误码，不崩溃 Worker。
