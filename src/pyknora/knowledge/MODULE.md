# knowledge · B 域（M3 知识资产 / M4 入库 / M8 迁移）

> 负责人：**B · 入库**
> 写入范围：`src/pyknora/knowledge/**`、`src/pyknora/worker/tasks.py`、迁移 `0100–0199`
> **接口与字段以 01/02 为准。**

## 1. 边界

**负责：**

- 知识库 CRUD（同租户名称唯一）、文档与版本、状态筛选、批量重试/删除、下载、覆盖、删除协调。
- 入库流水线：类型校验 → 解析 → 云 OCR → 多模态降级 → 二次审核 → 切片 → 双索引 → 原子发布。
- 单 URL 导入：平台固定白名单、管理员逐条确认、robots/许可/出站检查、归档、去重。
- WeKnora 迁移：`plan / apply / verify`。
- 为 C 提供活动范围与原文片段（`ContentReader`），为 A 提供工作区清理（`ContentMaintenance`）。

**不负责：** 检索与生成（C）、质量规则与评测（D）、身份与配置（A）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| catalog | `knowledge/catalog/` | 知识库 CRUD、删除协调 |
| documents | `knowledge/documents/` | 文档与版本、状态机、上传/下载/覆盖/批量 |
| ingestion | `knowledge/ingestion/` | 解析/OCR/降级/复核接入/切片/索引/发布 |
| url_import | `knowledge/url_import/` | 单 URL 合规导入 |
| migration | `knowledge/migration/` | WeKnora 迁移 CLI |
| adapters | `knowledge/adapters/` | 对外端口实现 |

## 3. 端口

**提供：** `KnowledgeScopePort.find_active_kbs`（A）、`ContentReader.active_scope/get_excerpt`（C）、`ContentMaintenance.schedule_workspace_cleanup`（A）。

**消费：** `AuthzPort`、`ModelConfigPort`、`RunPort`（A）；`PageQualityPort.review_ocr/review_vision`、`VisionPort.recognize`（D）；`ModelProviderPort.embed_texts`（C）；`IndexWritePort.upsert_pending/delete_version`（C）。

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `knowledge_bases` | 活动库 `(workspace_id, normalized_name)` 唯一 | `0100–0199` |
| `documents` | `active_version_id` 指向当前可用版本 | `0100–0199` |
| `document_versions` | `VersionStatus`、`sha256`、`published_at`、失败信息 | `0100–0199` |
| `source_archives` | 原件/网页归档（`storage_key`、URL、确认与许可） | `0100–0199` |
| `document_chunks` | `(version_id, chunk_ordinal)` 唯一；带 `locator` 与 `recognition_source` | `0100–0199` |
| `page_quality_records` | 初检/复核结论、`policy_version`、原因码 | `0100–0199` |
| `ingestion_jobs` / `ingestion_attempts` | 任务与尝试（`(job_id, attempt_no)` 唯一） | `0100–0199` |
| `deletion_jobs` | 文档/知识库/工作区清理任务 | `0100–0199` |
| `url_imports` | URL 导入与确认留痕 | `0100–0199` |
| `migration_mappings` | 源实体映射与校验和 | `0100–0199` |

原件写入私有持久卷（API 与 Worker 共享），表内只存 `storage_key` 与 `sha256`。

## 5. 接口规范

基础路径 `/api/v1`；`W = /workspaces/{workspace_id}`，`K = W/knowledge-bases/{kb_id}`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `W/knowledge-bases` | 列表 / 创建（同名 409 `KB_NAME_CONFLICT`） |
| GET/PATCH | `K` | 详情 / 编辑 |
| POST | `K/deletions` | 非空需确认令牌；202 `DeletionJobView` |
| GET | `K/documents?status=` | 列表与状态筛选 |
| GET | `K/documents/{document_id}` | 详情（有效旧版 + 最新失败状态） |
| POST | `K/uploads` | multipart，≤30,000,000 字节；同名 409 + `overwrite_token` |
| GET | `K/documents/{document_id}/versions/{version_id}/source` | 受控文件流 |
| POST | `K/document-retry-batches` | 批量重试，逐项 `ACCEPTED/SKIPPED/REJECTED` |
| POST | `K/document-deletion-batches` | 批量删除，立即撤销可见性 |
| GET | `W/ingestion-jobs/{job_id}` | 阶段、尝试、脱敏失败原因 |
| GET | `W/deletion-jobs/{job_id}` | 物理清理完成才成功 |
| GET/POST | `K/url-imports` | 列表 / 提交（`PENDING_CONFIRMATION`） |
| GET | `K/url-imports/{url_import_id}` | 详情 |
| POST | `K/url-imports/{url_import_id}/confirmation` | 仅 ADM，登记确认人与依据 |

任务载荷 `JobPayloadV1`：`schema_version=1`、`job_type`、`workspace_id`、`job_id`、`request_id`、`actor_id`、`actor_type`、`expected_attempt_no`、`target_id` + 可选资源 ID。

## 6. 技术栈

- 解析：**PDFium（`pypdfium2`）** 按页提取与渲染；**`python-docx`**；**Trafilatura**；TXT/MD 标准库解码与行号。
- OCR/多模态：独立 HTTP 适配器；凭据只读挂载；调用前校验租户出站授权。
- 任务：Procrastinate，业务记录与入队同事务；按租户+版本串行；解析/OCR/多模态/清理分别设并发额度。
- 分词：Jieba（与查询共用规则）。
- 抓取：HTTP(S) only，逐跳校验目标地址。
- 测试：pytest + `mocks/ocr|vision|embeddings`、临时目录、临时 schema、Fake 端口。

## 7. 任务

| JobType | 说明 |
| --- | --- |
| `INGEST_FILE` | 本地文件入库（需 kb/document/version） |
| `FETCH_URL` | URL 抓取、归档、入库（需 kb/url_import） |
| `CLEANUP_VERSION` / `CLEANUP_DOCUMENT` / `CLEANUP_KB` | 版本/文档/知识库清理 |
| `CLEANUP_WORKSPACE` | 工作区清理（由 A 触发） |

## 8. 单元测试

```powershell
make test-knowledge
# 等价于：uv run pytest src/pyknora/knowledge
```

| 测试 | 覆盖 |
| --- | --- |
| `catalog/tests` | 同租户重名 409、删除确认令牌、级联登记 |
| `documents/tests` | 30MB 边界（30,000,000 字节）、五格式、`VersionStatus` 四态、覆盖、批量逐项结果 |
| `ingestion/parsers/tests` | 损坏/空文件、真实类型不符、PDF 页码、DOCX 章节、TXT 行号、HTML 正文 |
| `ingestion/ocr/tests` | 直通、失败分类、页码映射 |
| `ingestion/tests` | 双索引就绪才发布、`active_version_id` 条件切换、重试幂等、降级接入 |
| `url_import/tests` | SSRF、白名单、robots、去重、确认留痕 |
| `migration/tests` | plan/apply 重跑幂等、异常清单、角色映射 |
| `tests/test_lifecycle_publish.py` | 上传→发布→覆盖→删除全链路（全 Fake 端口） |

## 9. 分阶段交付

| 阶段 | 任务 | 验收 |
| --- | --- | --- |
| 阶段 1 | `B-01` 契约与样本清单 | 契约样例齐全 |
| 阶段 2 | `B-02` CRUD/上传/入队 | 类型、大小、名称唯一 |
| 阶段 2 | `B-03` 解析 + 云 OCR | 页码与结构化输出 |
| 阶段 3 | `B-04` 降级/复核/发布 | 每页至多一轮降级；双索引切换 |
| 阶段 3 | `B-05` 批量与删除 | 立即阻断、清理完成 |
| 阶段 3–4 | `B-06` URL | s04 |
| 阶段 4 | `B-07` 迁移 | 幂等与核对 |
| 阶段 5 | `B-08` 复验 | 入库成功率 ≥ 98% |

## 10. 验收标准

- s02/s03/s04/s08 通过。
- 单文件 ≤ 30,000,000 字节；超限 413 `FILE_TOO_LARGE`，格式不符 415 `UNSUPPORTED_FILE_TYPE`。
- 双索引未就绪不切 `active_version_id`；切换后旧版不可检索/预览。
- 重试与重复投递不产生重复切片；过期尝试不得发布。
- 删除级联清除后才报成功；URL 拒绝内网/环回/保留地址并逐跳复核。

## PRD 追踪

| 任务 | PRD | 场景 |
| --- | --- | --- |
| `B-01` | `FR-003/004/005`；PRD `D-01` 迁移样本 | — |
| `B-02` | `FR-003`、`US-02`、`AC-02.1`~`02.4`、`AC-03.1/03.3` | s02 |
| `B-03` | `FR-004`、`US-03/04`、`AC-03.1/03.2`、`AC-04.1/04.2` | s02 |
| `B-04` | `FR-004` 补充（OCR 降级）、`AC-04.1`~`04.3` | s02、s03 |
| `B-05` | `FR-003`、`AC-02.3/02.4`、`AC-04.3` | s02 |
| `B-06` | `FR-005`、`US-05`、`AC-05.1`~`05.3` | s04 |
| `B-07` | PRD `D-01`；`FR-001/003/004` 映射 | s08 |
| `B-08` | `AC-03/04/05`、§8.1 入库成功率 | 发布门禁 |
