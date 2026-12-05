# knowledge · 知识库与文档生命周期

## 职责

**知识库**（`service.py` 的 `KnowledgeService`）

- 每个成员至多一个个人知识库；名称不要求全工作区唯一。普通用户首次使用时自动创建。
- 建库、改库、删库仅管理员；管理员替成员建库时归属人必须是本工作区启用的成员。
- 删除：软删知识库及其全部文档，检索与引用立即失效；非空时必须带 `confirm=true`。清理任务与软删在同一事务登记，提交后投递。

**文档与版本**（`DocumentService`）

- 文档归属人等于所在库的归属人；普通用户只能看到自己的文档，管理员看得到全部。
- 同库、同归属人、同文件名的未删除文档唯一（由部分唯一索引保证）。
- 版本号在事务内分配（先锁文档行），并发上传不会重号；同文档同内容哈希唯一。
- 删除文档为软删，同时登记清理任务。

**版本判定与发布**（`versioning.py`）

- `KnowledgeVersionJudge`：按「库归属人 + 知识库 + 文件名 + 内容哈希」判定 `NEW` / `UNCHANGED` / `CHANGED`。
- `KnowledgePublisher`：把版本置为 `READY` 并切换 `documents.active_version_id`；同一文档有更新的未失败版本时，晚完成的旧版本只置为就绪，不切换指针。
- `KnowledgeVersionStatus`：入库流水线驱动的 `QUEUED / PARSING / FAILED` 流转；已经是 `READY` 的版本不会被改回。

**原文读取**（`content_reader.py`）

- `active_scope`：当前用户可检索的生效版本集合（普通用户只含自己的文档）。
- `get_excerpt`：引用读取时实时二次鉴权。跨工作区 403、他人或不存在 404、文档已删除或版本已被替换 410、传入的 `quote_hash` 与当前正文不一致 410。正文按「切片正文 → 整篇原文 → 空」三级取值。

**库存在性**（`scope.py`）

- `KnowledgeScopeAdapter`：回答库是否存在、属于哪个工作区、归属人是谁，供鉴权层区分 403 与 404。

## 对外

- 类型与端口：`contracts/knowledge.py`。
- 路由（`/api/v1/workspaces/{w}`）：

| 路径 | 说明 |
| --- | --- |
| `GET`、`POST /knowledge-bases`；`POST /knowledge-bases/personal` | 列表 / 建库（管理员） / 确保个人库存在 |
| `GET`、`PATCH`、`DELETE /knowledge-bases/{kb_id}` | 详情、改名、删库（`?confirm=true`） |
| `GET .../knowledge-bases/{kb_id}/documents`；`POST .../documents` | 文档列表 / 创建空的逻辑文档 |
| `GET`、`DELETE .../documents/{document_id}`；`GET .../documents/{document_id}/versions` | 文档详情、删除、版本列表 |

上传与任务接口在 ingestion 模块。端口实现经 `app/container.py` 注入，本模块不引用其它业务模块。

## 测试

```powershell
uv run pytest src/pyknora/modules/knowledge
```

真实 PostgreSQL 上的归属隔离与删除清理见 `integration-tests/scenarios/s02_ingest_pipeline/`、`s05_cleanup/`。
