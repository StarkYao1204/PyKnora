# knowledge · M3 知识库与文档生命周期

## 职责

- 知识库 CRUD：建库/改库/删库仅管理员；同工作区名称唯一；删除需 `confirm=true`（非空时）。
- 文档：普通用户只能看到自己上传的文档，管理员看全部；同名约束与版本号在事务内分配。
- 版本：登记哈希、状态机（QUEUED / PARSING / READY / FAILED）、发布指针
  `documents.active_version_id` 由入库流水线切换。
- 删除：软删立即阻断检索与引用；`CLEANUP_DOCUMENT / CLEANUP_KB` 任务异步回收索引、切片与原件。
- `content_reader.py`：检索与引用的生效范围、二次鉴权、`quote_hash` 复核、切片正文读取。

## 对外

- 契约：`contracts/knowledge.py`（`VersionRef` / `SourceRef` / `SourceLocator`、
  `AttemptRef` / `JobPayloadV1`、`ActiveScope` / `SourceExcerpt`、`ContentReader` /
  `ContentMaintenance` / `VersionJudgePort` / `PublishPort`）。
- 路由：`/workspaces/{w}/knowledge-bases*`（CRUD、文档、版本、删除）。
- 端口实现经 `app/container.py` 注入；本模块不 import 其他业务模块。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/knowledge
```

真实 PG 的归属隔离与删除清理见 `integration-tests/scenarios/s02_ingest_pipeline/`、
`s05_cleanup/`。
