# knowledge · M3 知识库与文档生命周期

> 对应系统架构 M3 / PRD FR-003（知识库 CRUD、文档状态、覆盖更新、批量操作）。

**待开工（B 线）。** 契约已于 M0 定稿：`contracts/knowledge.py`
（VersionRef / SourceRef / SourceLocator、AttemptRef / JobPayloadV1、ActiveScope /
SourceExcerpt / HighlightRange / VersionDecision；端口 ContentReader / ContentMaintenance /
VersionJudgePort / PublishPort）。

开工时在本目录内按需建 `api.py / service.py / repository.py / models.py / tests/`
（布局见 [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md) §2）：
知识库 CRUD 与同租户名称唯一、文档与版本状态机、同名覆盖、来源归档、发布指针
（双索引就绪后切换 `active_version_id`）。

## 表结构草案（M0，定稿落 models.py + 迁移 01xx 在 M1）

> 跨模块只存 ID，不做外键（ADR-0003）。字段名为草案，最终以代码契约与迁移为准。

| 表 | 关键列 | 约束 |
| --- | --- | --- |
| `knowledge_bases` | id, workspace_id, name, description, created_at | unique(workspace_id, name)；name 非空 |
| `documents` | id, kb_id, workspace_id, name, active_version_id, deleted_at | active_version_id 指向当前生效版本；删除标记即时屏蔽 |
| `document_versions` | id, document_id, version_no, content_sha256, status(VersionStatus), source_id, created_at | 同内容哈希去重；v1→v2 递增 |
| `sources` | id, workspace_id, kb_id, document_id, version_id, source_type(SourceType), locator(JSON), content_sha256, imported_by, imported_at | 来源可追溯；locator 存原文锚点 |