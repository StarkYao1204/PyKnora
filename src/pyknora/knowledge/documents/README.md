# documents · 文档与版本

> 所属：B 域 knowledge · 负责人 B · 依据 01 §3、02 §3

## 1. 职责

- 上传（PDF/DOCX/TXT/MD/HTML，单文件 ≤ 30,000,000 字节）、列表、状态筛选、详情。
- `VersionStatus`：`QUEUED` / `PARSING` / `READY` / `FAILED`；`READY` 表示曾完整通过发布，当前可用还需匹配 `active_version_id`。
- 覆盖更新：旧版保持可用，新版独立 `version_id`；发布切换后旧版失效。
- 批量重试/删除（逐项 `ACCEPTED/SKIPPED/REJECTED`）、受控原件下载。

**不做：** 实际解析与索引（`ingestion`）、权限判定（A）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `K/documents?status=` | `Page<DocumentView>`；USE 仅见已发布文档元数据 |
| GET | `K/documents/{document_id}` | `DocumentView`；可同时返回有效旧版与最新失败状态 |
| POST | `K/uploads` | multipart `file` + 可选 `overwrite_token` → 202 `UploadAccepted{document,job}` |
| GET | `K/documents/{document_id}/versions/{version_id}/source` | 受控文件流；校验生效版本与权限 |
| POST | `K/document-retry-batches` | `BatchDocumentsInput{document_ids[1..100]}` → 202 `BatchResult` |
| POST | `K/document-deletion-batches` | 立即撤销可见性并登记清理 |
| GET | `W/ingestion-jobs/{job_id}` | `IngestionJobView`（`stage`、`attempt_no`、`failure`） |
| GET | `W/deletion-jobs/{job_id}` | `DeletionJobView` |

约定：

- 同名冲突 `409 CONFIRMATION_REQUIRED` + `confirmation_token`/`expires_at`，确认后带令牌重提。
- 超限 `413 FILE_TOO_LARGE`；格式不符 `415 UNSUPPORTED_FILE_TYPE`；空文件 `422 INVALID_REQUEST`。
- 二进制核对真实类型与结构；纯文本解码与内容校验。
- 上传先落私有卷并算 `sha256`，业务记录与入队同事务。

## 3. 依赖

- 表：`documents`、`document_versions`、`source_archives`、`ingestion_jobs/attempts`、`deletion_jobs`。
- 共享：`shared/storage/volume.py`、`hashing.py`。
- 端口：`AuthzPort`、`RunPort`（可选）；任务经 Procrastinate（`JobPayloadV1`）。

## 4. 技术栈

- FastAPI `UploadFile` 流式落盘；SQLAlchemy 2.x async。
- 状态迁移事务内完成，条件更新防并发。
- 测试：pytest + 临时目录 + 临时 schema + Fake 端口。

### 4.1 S-B2 内存 Repository 台账备注

> S-B2 内存 `InMemoryDocumentRepository` 仅用于 Fake 开发自测；不持久化、不支持多 Worker 共享数据。后续接入 `shared/db` 时新增 `PostgreSQLDocumentRepository`，遵守同一套 `DocumentRepository` Protocol，service / api 无改动。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/documents/tests
```

- 30,000,000 字节边界、空文件、真实类型不符。
- `VersionStatus` 迁移合法；`READY` 但非 `active_version_id` 不可检索。
- 覆盖生成新版本；切换前旧版可预览，切换后只返回新版。
- 批量逐项结果；重复上传同内容按去重处理。
- 下载越权 403/404；失效版本 410 `VERSION_UNAVAILABLE`。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 上传/列表/详情 |
| 阶段 2 | 状态机与失败原因 |
| 阶段 2 | 覆盖与版本 |
| 阶段 2 | 批量、下载 |
| 阶段 3 起 | s02 联调 |

## 7. 验收标准

- s02 五格式、覆盖、重试、级联删除通过。
- 状态语义符合 `VersionStatus`；失败保留旧版可用。
- 原件路径不越界；下载实时二次鉴权。
- 批量无权项返回不泄露存在性的错误，不中断其他项。
