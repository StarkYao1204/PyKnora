# CHANGELOG

本文件记录**契约版本、模块边界、验收口径**的变更。普通缺陷修复与内部重构记录在提交信息中，不在此重复。

## [Unreleased]

### Added

- **2026-12-01 · 对齐 P0 文件结构设计 v1.0**
  - 按 `PROJECT_STRUCTURE.md` 建立 `contracts / shared / platform / knowledge / rag / quality / app / worker / devtools` 骨架。
  - 建立顶层 `integration-tests / test-fixtures / mocks / docker / scripts / docs / .github` 目录。
  - 补齐四域 `MODULE.md`、各切片 `README.md`、集成与测试资产说明。
- **契约版本 `p0.1`（契约冻结阶段冻结）**
  - 冻结 DTO、枚举、错误码、SSE 五类事件与 12 个跨域端口。
  - 冻结跨域约定：域间不 import，只经 Protocol 端口；跨域数据库只存 ID。

### Changed

- **2026-12-01 · 按《01-统一接口契约》《02-统一数据与字段规范》回正文档口径**
  - 角色枚举统一：`WORKSPACE_ADMIN` / `CONTRIBUTOR` / `KNOWLEDGE_USER`（简称 ADM/CON/USE）；库授权 `READ/WRITE/MANAGE`。
  - 文档版本状态统一为 `VersionStatus = QUEUED / PARSING / READY / FAILED`；任务状态 `JobStatus` 单独定义。
  - 运行终态统一为 `RunStatus = RUNNING / COMPLETED / CANCELLED / FAILED / TIMEOUT`。
  - 审核结论统一为 `ReviewVerdict = PASS / FALLBACK / SKIP_BLANK / REJECT`；补充原因码。
  - 错误码统一为 `UPPER_SNAKE_CASE`（如 `KB_NAME_CONFLICT`、`CONFIRMATION_STALE`、`FILE_TOO_LARGE`），错误包络 `{error, request_id}`。
  - 基础路径统一为 `/api/v1`；`W/K/S` 路由缩写；`202` 异步登记语义。
  - 取消接口统一为 `POST S/runs/{run_id}/cancellation`（RUNNING 202 / 已终态 200）。
  - SSE 事件统一：`run.started` / `answer.delta` / `answer.citation` / `run.error` / `run.finished`；新增 `answer_kind`。
  - 端口统一为 01 §5 的 12 个：新增 `KnowledgeScopePort`，移除 `IngestTaskPort`（任务经 `JobPayloadV1`）；`ContentReader`、`ContentMaintenance` 保留。
  - 端口方法统一：`PageQualityPort.review_ocr/review_vision`、`VisionPort.recognize`、`IndexWritePort.upsert_pending/delete_version`、`RetrievalPort.hybrid_search`。
  - 表名回正：`model_configs`、`audit_events`、`ingestion_jobs/attempts`、`page_quality_records`、`deletion_jobs`、`migration_mappings`、`search_entries`。
  - 文件上限统一为 30,000,000 字节。
  - 根 `README.md`、`docs/api/*`、四域 `MODULE.md`、16 个切片 README、8 个场景 README 同步更新。

- **阶段制文档与 PRD 对齐**
  - 全部按日编号改为阶段 1–5，不绑定日期与钟点。
  - 根 `README.md` 增加“P0 功能与负责人”表；`PROJECT_STRUCTURE.md` 增加 §7“功能、任务与目录对照”。
  - 四域 `MODULE.md` 增加“PRD 追踪”表（任务 → `FR/US/AC` → 场景）。
  - 任务拆解合并进团队资料《PyKnora_P0_任务拆解与四人开发指南》，含 30 张任务卡、AC 验收点清单与文件落点。

- **契约文档入仓**：`docs/contracts/` 增加 01/02 副本；`README`、`PROJECT_STRUCTURE`、`contracts/README` 改为指向本地副本。
- **编号约定**：PRD 决策编号统一写作 `PRD-Dxx`，D 角色任务号保持 `D-xx`。

### Fixed

- 根 `README.md` 的启动命令由不存在的 `make dev-api` 改为 `scripts/dev-api.ps1`。
- `platform/MODULE.md` 迁移号段笔误。

## 契约版本

| 版本 | 状态 | 范围 | 说明 |
| --- | --- | --- | --- |
| `p0.1` | 冻结 | 全部 `contracts/**` | 契约冻结阶段产出，四域并行开发基线 |

## 模块边界变更规则

1. 新增/删除切片、调整域归属、改变端口归属 → 必须更新对应 `MODULE.md` 与本文件。
2. 契约 DTO 改名、改形状、改语义 → 提升契约版本，记录影响域与迁移方式。
3. 新增可选字段且不破坏兼容 → 记入本文件 `Added`，契约版本可保持。
4. 数据库表归属或命名变化 → 同步 `docs/architecture/data-ownership.md`。

## 验收口径变更

发布门禁与场景验收标准以 `integration-tests/README.md`、`docs/architecture/overview.md` §1.3 与各场景 `README.md` 为准；口径变化必须在此留档，并注明生效的候选版本。
