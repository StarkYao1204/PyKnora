# ingestion · 上传受理与入库流水线

## 职责

**上传受理**（`api.py`）

- 顺序：鉴权 → 后缀校验 → 边读边判大小（超限立即 413）→ 内容哈希 → 版本判定 → 登记文档 / 版本 → 确认 Embedding 配置与索引代次 → 原件与任务行同事务落库 → 投递。
- 受理结果：新内容 `201` + `job_id`；与生效版本或历史版本相同 `200 + SKIPPED`（后者附带 `note` 说明不会切换生效版本）；该版本仍在入库则返回原任务；之前失败的版本重新排队。
- 未配置 Embedding 时在登记任何数据之前拒绝，不留无人处理的文档。
- 文件名作为文档标题：只取文件名部分、去掉不可见字符，超过 255 个字符拒绝。
- 另有上传到个人库的入口（`POST /workspaces/{w}/documents/upload`，没有个人库时自动创建）。

**解析**（`parsing.py`、`ocr.py`）

- 按文件头识别格式：PDF（PDFium）、DOCX、图片、HTML（Trafilatura），其余按 UTF-8 文本（自动去掉 BOM）。
- PDF 逐页提取文字层；有效字符不足阈值的页渲染成图片，依次尝试本地 RapidOCR（进程内单例）和多模态模型；识别不可用时保留已有的原生文字。没有任何文字的页跳过，并把页号写进任务详情。
- 所有解析错误都是带中文说明的 `ParseError`，可以直接展示给用户。

**切片**（`chunking.py`）

- 两种策略：按行（TXT 等）与按章节（Markdown 标题）；PDF / DOCX 等没有标题的正文自动改用按行。
- 每片同时受行数上限与字符预算约束；超长单行优先在句末标点处断开；相邻切片保留重叠（字符口径为预算的八分之一，行数口径 `chunk_overlap` 是下限）。

**入库流水线**（`tasks.py`）

- 事务分段：领取即提交 → 慢活（读原件、解析、切片、嵌入）在事务外 → 写索引、写切片正文、发布、终结在同一事务 → 失败另起事务登记。
- 每个阶段上报进度并刷新心跳；嵌入阶段另有定时心跳。协程被取消时先把任务登记为超时失败。
- 失败分类（`failures.py`）：瞬时错误退避重排，确定性错误直接终结；自动重试次数有上限。

**任务控制与巡检**

- `postgres.py`：`PostgresJobControl` 的条件领取（入库任务还要求文档与知识库存活，被门禁拦下的任务收敛为 `CANCELLED`）、阶段与心跳、条件终结、失败登记；原文字节读取、代次解析、写索引前的失效门禁、带版本序号保护的发布。
- `maintenance.py`：`sweep_stuck` 巡检卡死与丢失消息的任务；`retry` 手动重试失败的入库 / 清理任务（迁移与重建任务除外）。
- `queue.py`：`TaskQueue` 及两种实现——`CeleryQueue`（只投递）与 `InlineQueue`（进程内执行）；两种模式下投递失败都收敛为 `QUEUE_UNAVAILABLE`。

**删除清理**（`cleanup.py`）

- `CleanupScheduler` 在删除事务内登记任务，提交后尽力投递（失败留给巡检补投）。
- `CleanupStore` 按文档或整库分批删除切片正文与原件，语句自带「目标已软删」守卫，重复执行安全。

**其它**

- `chunk_store.py`：切片正文写入 `document_chunks`（记录精确的起止偏移与定位），以及按 `chunk_id` 回读。
- `rebuild.py`：全量重建用的「重解析 + 切片」构建器。
- `models.py`：`ingest_jobs`、`job_attempts`、`source_blobs`、`document_chunks`。
- `assembly.py`：不连数据库的开发装配，供单测端到端跑通流水线。

## 对外

- 类型与端口：`contracts/ingestion.py`、`contracts/knowledge.py` 的 `JobPayloadV1` / `AttemptRef`。
- 路由（`/api/v1/workspaces/{w}`）：

| 路径 | 说明 |
| --- | --- |
| `POST /knowledge-bases/{kb_id}/documents/upload` | 上传到指定知识库，可带 `document_id` 表示上传新版本 |
| `POST /documents/upload` | 上传到自己的个人库 |
| `GET /ingestion-jobs/{job_id}` | 任务状态；成功时如带解析提示，放在 `failure_reason` |
| `POST /ingestion-jobs/{job_id}/retry` | 重试失败的任务（`202`） |

## 测试

```powershell
uv run pytest src/pyknora/modules/ingestion
```

真实 PostgreSQL / Celery 见 `integration-tests/scenarios/s02_ingest_pipeline/`、`s03_queue_chain/`、`s05_cleanup/`、`s07_recognition/`。
