# CHANGELOG

本文件记录**契约版本、模块边界、验收口径**的变更。普通缺陷修复与内部重构记录在提交信息中，不在此重复。

## [Unreleased]

### Added

- **2026-12-01 · 对齐 P0 文件结构设计 v1.0**
  - 按 `PROJECT_STRUCTURE.md` 建立 `contracts / shared / platform / knowledge / rag / quality / app / worker / devtools` 骨架。
  - 建立顶层 `integration-tests / test-fixtures / mocks / docker / scripts / docs / .github` 目录。
  - 补齐四域 `MODULE.md`、各切片 `README.md`、集成与测试资产说明。
- **契约版本 `p0.1`（D01–D03 冻结）**
  - 冻结 DTO、枚举、错误码、SSE 五类事件与 12 个跨域端口。
  - 冻结跨域约定：域间不 import，只经 Protocol 端口；跨域数据库只存 ID。

### Changed

- **2026-12-01 · 对齐《P0 系统架构》定稿**
  - 文档解析选型修正：PDF → **PDFium（`pypdfium2`）**；HTML/网页 → **Trafilatura**；DOCX → `python-docx`。
  - 三角色命名统一为 `workspace_admin` / `content_contributor` / `knowledge_user`（原 Owner/Admin/Member 作废）。
  - 文档**用户可见状态**收敛为四态：`queued` / `parsing` / `completed` / `failed`。
  - 运行终态补齐为四态：`COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT`。
  - 取消验收口径统一为 **1 秒内停止新增**（`AC-09.1/09.2`，原 2 秒作废）。
  - 表名对齐架构实体：`workspace_model_configs`、`execution_audits`、`workspace_members`、`ingestion_jobs`、`document_chunks`、`source_archives`、`chat_messages`。
  - 越权口径：直接读取异工作区资源返回 **403**（`AC-01.3`），本租户内不存在才 404。
  - 端口方法名对齐：`stream_chat` / `embed_texts` / `rerank` / `probe` / `hybrid_search`。
  - `docs/architecture/overview.md` 收录系统架构全文；`module-map.md`、`data-ownership.md` 按 M1–M8 与实体重写。
  - 根 `README.md` 增补技术栈、七项上线门槛、角色与关键状态。

### Fixed

- 根 `README.md` 的启动命令由不存在的 `make dev-api` 改为 `scripts/dev-api.ps1`。

## 契约版本

| 版本 | 状态 | 范围 | 说明 |
| --- | --- | --- | --- |
| `p0.1` | 冻结 | 全部 `contracts/**` | D01–D03 产出，四域并行开发基线 |

## 模块边界变更规则

1. 新增/删除切片、调整域归属、改变端口归属 → 必须更新对应 `MODULE.md` 与本文件。
2. 契约 DTO 改名、改形状、改语义 → 提升契约版本，记录影响域与迁移方式。
3. 新增可选字段且不破坏兼容 → 记入本文件 `Added`，契约版本可保持。
4. 数据库表归属或命名变化 → 同步 `docs/architecture/data-ownership.md`。

## 验收口径变更

发布门禁与场景验收标准以 `integration-tests/README.md`、`docs/architecture/overview.md` §1.3 与各场景 `README.md` 为准；口径变化必须在此留档，并注明生效的候选版本。
