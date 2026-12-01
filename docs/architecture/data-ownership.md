# 数据归属与跨域读写边界

> **唯一依据：** `02-统一数据与字段规范.md`（逻辑结构）与 `01-统一接口契约.md` §5–§6（端口与任务）。
> 表名为逻辑数据表；迁移由归属人提交，A 合并编号。

## 1. 原则

1. **单库多域**：同一 PostgreSQL；`workspace_id` 是租户隔离键。
2. **一个表只有一个写方**：跨域只经端口或本域公开接口。
3. **跨域只存 ID**：不建跨域外键；资源归属由 `workspace_id` + 父级标识校验。
4. **同域内保留外键**；迁移分段：A `0001–0099`，B `0100–0199`，C `0200–0299`。
5. **枚举与字段名以 02 为准**（`UPPER_SNAKE_CASE`）。

## 2. 表归属

### A 域

| 表 | 关键字段/约束 |
| --- | --- |
| `users` | `user_id`、`username`（规范化唯一）、`display_name`、`password_hash`、`created_at` |
| `workspaces` | `workspace_id`、`name`、`created_at`、`deleted_at`；删除态立即阻断普通访问 |
| `workspace_members` | 键 `(workspace_id, user_id)`；`role`、`can_create_kb`、`created_at` |
| `kb_access` | 键 `(workspace_id, kb_id, user_id)`；`level`（`READ/WRITE/MANAGE`） |
| `auth_sessions` | `auth_session_id`、`user_id`、`token_hash`、`expires_at`、`revoked_at` |
| `model_configs` | `(workspace_id, model_type, config_version)` 唯一；密文与密钥版本；同租户同用途仅一个 `ACTIVE` |
| `runs` | `RunView` 持久字段 + `actor_id`、`actor_type`、`cancel_requested_at`；`request_id` 关联 |
| `audit_events` | `AuditEventView` 字段白名单；租户与时间索引 |

### B 域

| 表 | 关键字段/约束 |
| --- | --- |
| `knowledge_bases` | `normalized_name`、`deleted_at`；活动库 `(workspace_id, normalized_name)` 唯一 |
| `documents` | `workspace_id`、`kb_id`、`document_id`、`filename`、`normalized_name`、`active_version_id`、`deleted_at` |
| `document_versions` | `VersionRef`、`version_no`、`status`（`VersionStatus`）、`source_type`、`sha256`、`published_at`、失败信息 |
| `source_archives` | `VersionRef`、`storage_key`、`filename`、`media_type`、`size_bytes`、`sha256`；网页补 `title`、`original_url`、`final_url`、`normalized_url`、`fetched_at`、确认人与许可依据 |
| `document_chunks` | `SourceRef`、`chunk_ordinal`、`text`、`locator`、`recognition_source`、`attempt_id`；`(version_id, chunk_ordinal)` 唯一 |
| `page_quality_records` | `VersionRef`、`job_id`、`attempt_id`、`page_no`、`stage`、`recognition_source`、`policy_version`、`verdict`、`reason_codes`、`checked_at` |
| `ingestion_jobs` / `ingestion_attempts` | job：`job_type`、`status`、`current_attempt_id`、`attempt_no`、`failure`、幂等指纹；attempt：`AttemptRef`、`run_id`、`(job_id, attempt_no)` 唯一 |
| `deletion_jobs` | `target_type`（`WORKSPACE/KNOWLEDGE_BASE/DOCUMENT`）、`status` |
| `url_imports` | `UrlImportView` + 许可/确认依据；`(kb_id, normalized_url)` 去重 |
| `migration_mappings` | 键 `(source_instance_id, source_entity_type, source_id, workspace_id)`；目标 ID、源校验和、结果 |

### C 域

| 表 | 关键字段/约束 |
| --- | --- |
| `chat_sessions` | `owner_user_id`、`workspace_id`、`session_id`、标题与时间戳 |
| `chat_messages` | 同会话 `ordinal` 唯一；`answer_kind`、`visibility`、证据范围 |
| `citation_bindings` | `(message_id, number)` 唯一；内部绑定 `SourceRef` |
| `search_entries` | 键 `(workspace_id, version_id, chunk_id, embedding_config_id)`；向量维度与配置过滤先于距离计算；GIN 全文列 |

## 3. 跨域读写矩阵

| 场景 | 读方 | 写方 | 通道 |
| --- | --- | --- | --- |
| 鉴权判定 | B、C | A | `AuthzPort.resolve/require_kbs/recheck_actor` |
| 取模型配置 | B、C | A | `ModelConfigPort.get_runtime` |
| 运行/终态/审计 | C | A | `RunPort.start/finish/cancel_requested/audit` |
| 会话归属 | A | C | `ChatScopePort.assert_owner` |
| 知识库有效性 | A | B | `KnowledgeScopePort.find_active_kbs` |
| 已发布内容范围 | C | B | `ContentReader.active_scope` |
| 原文片段预览 | C | B | `ContentReader.get_excerpt` |
| 工作区清理 | A | B | `ContentMaintenance.schedule_workspace_cleanup` |
| 索引写入/清理 | B | C | `IndexWritePort.upsert_pending/delete_version` |
| 页质量判定 | B | D | `PageQualityPort.review_ocr/review_vision` |
| 页图识别 | B | D | `VisionPort.recognize` |

## 4. 一致性与可见性

- **发布**：向量与关键词双索引就绪后，B 以条件更新切换 `active_version_id`；旧版即刻不可检索、不可预览，物理清理可异步。
- **覆盖失败**：保留旧版服务，同时暴露新版失败状态。
- **删除**：非空知识库需确认令牌；确认后立即撤销可见性并挡住在途发布；原件、记录、切片、索引清理完成才报成功。
- **重试**：取得当前尝试执行权后清理未发布中间数据；切片按 `(version_id, chunk_ordinal)` 幂等写入。
- **字符串版本**：`VersionStatus.READY` 表示曾完整发布；当前是否可用还需匹配 `active_version_id` 与未删除条件。
- **迁移**：新 Embedding 配置先探测保存，`EmbeddingMigrationPlan` 限定目标配置与有效版本快照，对账完整后 A 才切换。

## 5. 原文定位

| 层级 | 必需信息 |
| --- | --- |
| 回答引用 | `message_id`、`number`、`document_id`、`version_id`、`chunk_id` |
| 切片位置 | `SourceLocator.kind`：`PDF_PAGE`（`page_no`、`page_end?`、`bbox?`）/ `SECTION`（`section_path`、`anchor?`）/ `TEXT_LINES`（`line_start`、`line_end`）/ `WEB_SECTION`（`source_url`、`section_path`、`anchor?`） |
| 页质量记录 | 租户、版本、尝试、页码、识别路径、`policy_version`、`verdict`、`reason_codes` |
| 文档版本 | 来源归档、`sha256`、发布与失效状态 |
| 原始来源 | 文件名、`storage_key`、`sha256`；网页另有标题、原始/最终 URL、抓取时间、确认与许可 |

PDF 保持原始页号（含 OCR/多模态页）；DOCX、MD、HTML 用章节路径；TXT 用行号/段落；网页用审核后的归档 URL。
