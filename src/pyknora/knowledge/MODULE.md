# knowledge · B 域（M3 知识资产 / M4 入库 / M8 迁移）

> 负责人：**B · 入库**
> 写入范围：`src/pyknora/knowledge/**`、`src/pyknora/worker/tasks.py`、本域迁移（`0100–0199`）
> 复核人：B 主笔，D 复核质量接口，C 复核索引与内容读取

## 1. 边界

**负责：**

- 知识库 CRUD（同租户名称唯一）、文档与版本、用户可见状态（排队中/解析中/已完成/解析失败）、批量操作、下载、覆盖更新、删除协调。
- 入库流水线：格式识别 → 解析 → 云 OCR → 多模态降级 → 二次审核 → 切片 → 双索引 → 原子发布。
- 单 URL 导入：平台固定白名单、管理员逐条确认、robots/许可/出站检查、归档、去重。
- WeKnora 迁移：`plan / apply / verify`。
- 为 C 提供已发布内容读取，为 A 提供内容侧维护。

**不负责：** 检索与生成（C）、识别质量策略与评测（D）、身份与授权（A）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| catalog | `knowledge/catalog/` | 知识库 CRUD、删除协调 |
| documents | `knowledge/documents/` | 文档与版本、状态机、下载、覆盖、批量 |
| ingestion | `knowledge/ingestion/` | 解析/OCR/降级/复核接入/切片/索引/发布 |
| url_import | `knowledge/url_import/` | 单 URL 合规导入 |
| migration | `knowledge/migration/` | WeKnora 迁移 CLI |
| adapters | `knowledge/adapters/` | 对外端口实现 |

## 3. 端口

**提供：** `ContentReader`（C）、`ContentMaintenance`（A）、`IngestTaskPort`（B、A）。

**消费：** `AuthzPort`、`ModelConfigPort`、`RunPort`（A）；`PageQualityPort`、`VisionPort`（D）；`IndexWritePort`（C）。

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `knowledge_bases` | 知识库，`(workspace_id, name)` 唯一 | `0100–0199` |
| `documents` | 文档，`active_version_id` 指向发布版本 | `0100–0199` |
| `document_versions` | 版本、内容哈希、发布/失效状态 | `0100–0199` |
| `source_archives` | 文件/网页来源归档（标题、URL、抓取时间、许可） | `0100–0199` |
| `document_chunks` | 切片，`(version_id, ordinal)` 唯一，带定位 | `0100–0199` |
| `ingestion_jobs` | 任务尝试、识别路径、错误分类 | `0100–0199` |
| `url_imports` | URL 导入与确认留痕 | `0100–0199` |

原件写入私有持久卷（`shared/storage`，API 与 Worker 共享），表内只存相对路径与 `sha256`。

## 5. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/knowledge-bases` | 列表/创建（同名 409） |
| `GET/PUT/DELETE` | `/knowledge-bases/{kb_id}` | 详情/编辑/删除（非空需二次确认） |
| `POST` | `/knowledge-bases/{kb_id}/documents` | 上传（multipart，≤30MB，五格式） |
| `GET` | `/knowledge-bases/{kb_id}/documents?status=` | 列表与状态筛选 |
| `GET` | `/documents/{doc_id}` | 详情与版本状态 |
| `POST` | `/documents/batch` | 批量删除/重试，按单项返回结果 |
| `GET` | `/documents/{doc_id}/download` | 下载原件（实时二次鉴权） |
| `PUT` | `/documents/{doc_id}/content` | 覆盖更新（新版本） |
| `POST/GET` | `/url-imports` | 提交 / 查询 |
| `POST` | `/url-imports/{id}/confirm` | 管理员人工确认并留痕 |

任务载荷 `JobPayloadV1`：`workspace_id`、`kb_id`、`doc_id`、`version_id`、`attempt_id`、`idempotency_key`。

## 6. 技术栈

- 解析：**PDFium（`pypdfium2`）** 按页提取文本并渲染待识别页；**`python-docx`** 解析 DOCX；**Trafilatura** 提取 HTML/网页正文；TXT/MD 走标准库解码与行号锚点。
- OCR/多模态：独立 HTTP 适配器，凭据只读挂载，调用前校验租户出站授权。
- 任务：Procrastinate（PostgreSQL 队列），业务记录与任务同事务；按租户+文档版本串行；解析/OCR/多模态/清理分别设并发额度。
- 中文分词：Jieba（与查询共用同一套规则）。
- 抓取：HTTP(S) only，逐跳校验目标地址。
- 测试：pytest + `mocks/ocr|vision`、临时目录、临时 schema、Fake 端口。

## 7. 任务（Worker）

| 任务 | 说明 |
| --- | --- |
| `knowledge.ingest_document` | 单次入库尝试（解析→OCR→降级→复核→切片→索引→发布） |
| `knowledge.fetch_url` | 抓取 + 合规校验 + 归档 + 去重 |
| `knowledge.rebuild_index` | 覆盖/删除后的索引维护 |
| `knowledge.migrate_verify` | 迁移后抽样校验（可选） |

## 8. 单元测试

```powershell
make test-knowledge
# 等价于：uv run pytest src/pyknora/knowledge
```

| 测试 | 覆盖 |
| --- | --- |
| `catalog/tests` | 同租户重名 409、删除二次确认、级联登记 |
| `documents/tests` | 30MB 边界、五格式、四态状态机、覆盖、重试、批量按单项返回 |
| `ingestion/parsers/tests` | 损坏/空文件、真实类型不符、PDF 页码、DOCX 标题路径、TXT 行号、HTML 正文清洗 |
| `ingestion/ocr/tests` | 直通、失败分类、页码映射 |
| `ingestion/tests` | 双索引就绪才发布、`active_version_id` 切换、失败重试幂等、降级接入 |
| `url_import/tests` | SSRF、白名单、robots、去重、确认留痕 |
| `migration/tests` | plan/apply 重跑幂等、异常清单、字段与角色映射 |
| `tests/test_lifecycle_publish.py` | 上传→发布→覆盖→删除全链路（全 Fake 端口） |

## 9. 分阶段交付

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| D01–D03 | 契约参与冻结；`JobPayloadV1`；Fake | 契约测试绿 |
| D04–D07 | catalog + documents 四态状态机（第一波） | 重名/覆盖/删除单测绿 |
| D08–D11 | 五格式解析 + OCR + 切片 + 双索引发布 | 解析样例与发布幂等绿 |
| D12–D18 | URL 导入合规链路（第二波） | s04 通过 |
| D19–D24 | 迁移 CLI + 真实质量端口接入 | s02、s03、s08 通过 |
| D25–D27 | 复验与证据 | 七项门槛材料 |

## 10. 验收标准

- s02 五格式、覆盖、重试、级联删除；s03 两类降级与二次复核；s04 合规与去重；s08 迁移与评测门禁。
- 单文件 ≤ 30MB；超限 413，格式不符 415，空文件 400。
- 双索引未全部就绪不得切换 `active_version_id`；切换后旧版不可检索/预览。
- 重试与重复投递不产生重复切片；过期任务尝试不得发布内容。
- 删除级联清除原件、记录、切片与索引后才报完成，失败可重试。
- URL 导入拒绝内网/环回/保留地址，重定向逐跳复核；未确认不入队。
