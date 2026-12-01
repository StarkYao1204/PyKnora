# s02 · 文件入库与发布

> 主要域：B · 复核：B、C、D

## 目标

验证五格式上传、任务阶段推进、双索引发布、覆盖、重试与级联删除。

## 前置

- compose 依赖就绪；样例 `test-fixtures/documents/`（五格式 + 损坏/空/超大）。
- 已建知识库与授权。

## 步骤

1. 依次 `POST K/uploads` 上传 PDF/DOCX/TXT/MD/HTML，轮询 `W/ingestion-jobs/{job_id}` 至 `SUCCEEDED`，文档 `VersionStatus=READY` 且为 `active_version_id`。
2. 对同一文档覆盖更新，生成新 `version_id`。
3. 构造解析失败，`POST K/document-retry-batches` 重试至成功。
4. `POST K/deletions` 删除知识库（非空需确认令牌），检查 `W/deletion-jobs/{job_id}`。
5. 校验边界：30,000,000 字节、格式不符、空文件。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S02-1 | 五格式均 `READY`；`SourceLocator` 正确（PDF 页号 / 章节 / 行号 / 网页 URL） |
| S02-2 | 覆盖生成新版本；切换前旧版可预览，切换后检索只返回新 `active_version_id`，旧版不可检索/预览 |
| S02-3 | 失败重试幂等：不产生重复 `document_chunks`；过期 `attempt_id` 不能发布 |
| S02-4 | 删除立即撤销可见性；原件、切片、索引清理完成后 `DeletionJobView` 才成功 |
| S02-5 | 超限 `413 FILE_TOO_LARGE`；格式不符 `415 UNSUPPORTED_FILE_TYPE`；空文件 `422 INVALID_REQUEST` |
| S02-6 | 批量操作逐项返回 `ACCEPTED/SKIPPED/REJECTED`，无权项不泄露存在性 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s02_file_ingest_publish
```
