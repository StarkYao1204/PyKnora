# documents · 文档与版本

> 所属：B 域 knowledge · 负责人 B

## 1. 职责

- 上传（五格式：PDF / DOCX / TXT / MD / HTML）、列表、状态筛选、详情。
- **用户可见状态四态**：`queued`（排队中）、`parsing`（解析中）、`completed`（已完成）、`failed`（解析失败）。内部阶段（OCR/多模态/索引）不对外暴露。
- 覆盖更新：旧版保持可用，新版以独立 `version_id` 解析；发布切换后旧版失效。
- 批量删除/重试（按单项返回成功/失败/无权）、原件下载（实时二次鉴权）。

**不做：** 实际解析与索引（`ingestion`）、权限判定（A）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/knowledge-bases/{kb_id}/documents` | multipart；单文件 ≤ 30MB；超限 413，格式不符 415，空文件 400 |
| `GET` | `/knowledge-bases/{kb_id}/documents?status=` | 列表与状态筛选 |
| `GET` | `/documents/{doc_id}` | 详情（当前版本、历史版本、失败页码与原因） |
| `POST` | `/documents/batch` | 批量 `{action: delete|retry, ids[]}` |
| `GET` | `/documents/{doc_id}/download` | 原件下载（实时二次鉴权） |
| `PUT` | `/documents/{doc_id}/content` | 覆盖更新；同名覆盖需确认 |

约定：

- 二进制文件核对真实类型与结构；纯文本进行解码与内容校验。
- 网关请求体限制预留 multipart 开销，应用按实际文件流强制单文件上限。
- 上传先落私有卷并算 `sha256`，再登记版本并与入队任务**同事务**提交。

## 3. 依赖

- 表：`documents`、`document_versions`、`source_archives`。
- 共享：`shared/storage/volume.py`、`hashing.py`。
- 端口：`IngestTaskPort`（本域）、`AuthzPort`（A）、`RunPort`（可选）。

## 4. 技术栈

- FastAPI `UploadFile` 流式落盘；SQLAlchemy 2.x async。
- 状态迁移在事务内完成，条件更新防止并发覆盖。
- 测试：pytest + 临时目录 + 临时 schema + Fake 入库端口。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/knowledge/documents/tests
```

- 30MB 边界（29.9MB 通过 / 30.1MB 413）、空文件 400、真实类型不符 415。
- 四态状态机：不可跳级、不可回退；失败可重试。
- 覆盖生成新版本；切换前旧版可预览，切换后只返回新版。
- 批量操作按单项返回结果；重复上传同内容按去重策略处理。
- 下载越权 403/404。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D04 | 上传/列表/详情 |
| D05 | 四态状态机与失败原因 |
| D06 | 覆盖更新与版本 |
| D07 | 批量操作、下载 |
| D12+ | 与 ingestion 真实联调（s02） |

## 7. 验收标准

- s02 五格式、覆盖、重试、级联删除通过。
- 状态迁移符合四态；失败保留旧版可用并显示新版失败原因。
- 原件目录不含越界路径；下载需实时二次鉴权。
- 批量操作对无权项返回明确结果，不因单项失败中断其他项。
