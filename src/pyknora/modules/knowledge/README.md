# knowledge · M3 知识库与文档生命周期

> 对应系统架构 M3 / PRD FR-003（知识库 CRUD、文档状态、覆盖更新、批量操作）。

**待开工。** 契约已有骨架：`contracts/knowledge.py`
（VersionRef / SourceRef / SourceLocator、ContentReader / ContentMaintenance）。

开工时在本目录内按需建 `api.py / service.py / repository.py / models.py / tests/`
（布局见 [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md) §2）：
知识库 CRUD 与同租户名称唯一、文档与版本状态机、同名覆盖、来源归档、发布指针
（双索引就绪后切换 `active_version_id`）。
