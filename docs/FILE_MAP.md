# PyKnora 项目文件结构说明

> 依据当前工作区生成，覆盖除 `.git/`、`.venv/`、`dist/`、缓存外的全部文件。
> 用途列优先取 `PROJECT_STRUCTURE.md` 的目录注释；无注释时按文件约定推断。
> 域/模块与任务号对应《PyKnora_P0_任务拆解与四人开发指南》。
> 生成时点：当前工作区共 307 个文件（含本文件，不含缓存与构建产物）。

## 1. 阅读方式

| 标记 | 含义 |
| --- | --- |
| `A/B/C/D` | 四个开发域与负责人 |
| `M1–M8` | 系统架构模块 |
| `A-01`…`D-07` | 30 个任务号 |
| 契约 | `docs/contracts/01`、`02`，跨域唯一依据 |

## 2. 一级目录总览

| 目录 | 内容 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/contracts/` | DTO、枚举、端口、SSE | 契约 · 四人 | A-01/B-01/C-01/D-01 |
| `docs/contracts/` | 接口契约与字段规范副本 | 契约 · 四人 | — |
| `src/pyknora/shared/` | db/security/web/observability/storage/testing | A + D | A-01~A-04/D-01 |
| `src/pyknora/platform/` | 登录、租户、模型配置、运行控制、运维 | A · M1/M2/M7 | A-01~A-08 |
| `src/pyknora/knowledge/` | 知识库、文档、入库、URL、迁移 | B · M3/M4/M8 | B-01~B-08 |
| `src/pyknora/rag/` | 模型适配、检索、问答、引用 | C · M2/M5/M6 | C-01~C-07 |
| `src/pyknora/quality/` | 多模态、质量规则、评测 | D · M4/M8 | D-01~D-07 |
| `src/pyknora/app/` | FastAPI 装配与依赖注入 | A · 装配 | A-01~A-06 |
| `src/pyknora/worker/` | Procrastinate Worker | B · 装配 | B-04/B-07 |
| `src/pyknora/devtools/` | Fake、种子、测试支撑 | D | D-01 |
| `migrations/` | Alembic 迁移链 | A | A-01 |
| `integration-tests/` | 契约回归与 s01–s08 | D | D-06 |
| `test-fixtures/`、`mocks/` | 测试数据与外部服务替身 | D | D-01/D-04 |
| `docker/`、`scripts/` | 部署、Nginx、脚本 | A | A-06/A-08 |
| `docs/` | 架构、API、ADR、契约、模块索引 | 文档 | — |
| `.github/` | CODEOWNERS 与 CI | D/A | D-01/D-07 |

## 3. 逐文件说明

> 路径相对仓库根；`tests/` 为单元测试目录；`.gitkeep` 表示空目录占位。

### 3.1 工程根文件（11 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `.env.example` | 运行配置样例（不含真实密钥） | A · 工程 | A-01 |
| `.gitignore` | 忽略 .env、secrets、var、dist、缓存 | A · 工程 | A-01 |
| `.python-version` | Python 版本锚点 | A · 工程 | A-01 |
| `CHANGELOG.md` | 契约版本、模块边界与验收口径变更记录 | 全员 · 工程 | — |
| `Makefile` | 统一入口：test-<域>、lint、up、migrate、seed | A · 工程 | A-01 |
| `PROJECT_STRUCTURE.md` | 本结构设计：冻结区、依赖规则、测试与分工 | 全员 · 工程 | — |
| `README.md` | 项目定位、四域索引、快速开始入口 | 全员 · 工程 | — |
| `pyproject.toml` | 唯一依赖与构建清单（共享工程配置） | A · 工程 | A-01 |
| `src/pyknora/__init__.py` | 包入口与版本号 | A · 包根 | A-01 |
| `src/pyknora/settings.py` | 部署级配置模型（非业务规则） | A · 包根 | A-01 |
| `uv.lock` | 依赖锁文件（团队统一版本） | A · 工程 | A-01 |

### 3.2 契约 contracts（17 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/contracts/README.md` | 契约版本 p0.1、端口清单、变更流程 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/auth.py` | 登录、成员、库授权、AuthContext/AuthorizedScope | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/common.py` | ApiResponse、Page、Ack、健康视图 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/enums.py` | 角色、状态、阶段、审核结论等统一枚举 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/errors.py` | 错误码、ApiError、FailureView、DomainError | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/knowledge.py` | 知识库、文档版本、任务、URL、SourceRef/Locator | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/model_config.py` | 模型配置、探测、ModelRuntime、迁移计划 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/ports.py` | 12 个跨域 Protocol 端口 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/qa.py` | 会话、消息、检索证据、引用 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/quality.py` | 页输入、识别候选、审核决策、评测报告 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/runtime.py` | 执行预算、运行终态、取消信号、审计事件 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/sse.py` | run.started/answer.delta/answer.citation/run.error/run.finished 五类事件 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/tests/conftest.py` | 固定 UUID/时间/样例夹具 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/tests/test_dto_shapes.py` | DTO 必填/可选/拒绝未知字段 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/tests/test_enums.py` | 枚举值与兼容性 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/tests/test_ports.py` | 端口签名与 Fake 实现一致性 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |
| `src/pyknora/contracts/version.py` | 契约版本常量与兼容窗口 | 契约 · 四人共管 | A-01/B-01/C-01/D-01 |

### 3.3 共享层 shared（25 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/shared/README.md` | 共享层允许内容、归属与评审规则 | 共享层 | — |
| `src/pyknora/shared/db/base.py` | 声明式 Base 与命名约定 | A · 共享 db | A-01/A-02 |
| `src/pyknora/shared/db/engine.py` | 连接池与数据库 URL 解析 | A · 共享 db | A-01/A-02 |
| `src/pyknora/shared/db/tests/.gitkeep` | 空目录占位 | A · 共享 db | A-01/A-02 |
| `src/pyknora/shared/db/transaction.py` | 跨端口同事务连接封装 | A · 共享 db | A-01/A-02 |
| `src/pyknora/shared/observability/logging.py` | request_id/run_id 字段化日志 | A · 共享 observability | A-04 |
| `src/pyknora/shared/observability/redaction.py` | 密钥、正文、Cookie 脱敏规则 | A · 共享 observability | A-04 |
| `src/pyknora/shared/observability/tests/.gitkeep` | 空目录占位 | A · 共享 observability | A-04 |
| `src/pyknora/shared/observability/tracing.py` | 运行链路追踪 | A · 共享 observability | A-04 |
| `src/pyknora/shared/security/csrf.py` | CSRF 令牌签发与轮换 | A · 共享 security | A-02/A-03 |
| `src/pyknora/shared/security/envelope.py` | 主密钥版本与 API Key 加解密 | A · 共享 security | A-02/A-03 |
| `src/pyknora/shared/security/passwords.py` | 加盐哈希与校验 | A · 共享 security | A-02/A-03 |
| `src/pyknora/shared/security/tests/.gitkeep` | 空目录占位 | A · 共享 security | A-02/A-03 |
| `src/pyknora/shared/storage/hashing.py` | 原件 sha256 与校验 | A · 共享 storage | B-02 |
| `src/pyknora/shared/storage/tests/.gitkeep` | 空目录占位 | A · 共享 storage | B-02 |
| `src/pyknora/shared/storage/volume.py` | 租户/版本目录与安全路径 | A · 共享 storage | B-02 |
| `src/pyknora/shared/testing/clock.py` | 可控时钟 | D · 共享 testing | D-01 |
| `src/pyknora/shared/testing/factories.py` | 双租户/文档/消息工厂 | D · 共享 testing | D-01 |
| `src/pyknora/shared/testing/port_fakes.py` | 端口 Fake 的公共基类 | D · 共享 testing | D-01 |
| `src/pyknora/shared/testing/tests/.gitkeep` | 空目录占位 | D · 共享 testing | D-01 |
| `src/pyknora/shared/tests/.gitkeep` | 空目录占位 | 共享层 | — |
| `src/pyknora/shared/web/errors.py` | DomainError 到 HTTP/SSE 的映射 | A · 共享 web | A-01/A-04 |
| `src/pyknora/shared/web/idempotency.py` | 幂等键与请求指纹 | A · 共享 web | A-01/A-04 |
| `src/pyknora/shared/web/pagination.py` | 游标分页编解码 | A · 共享 web | A-01/A-04 |
| `src/pyknora/shared/web/tests/.gitkeep` | 空目录占位 | A · 共享 web | A-01/A-04 |

### 3.4 A · 平台 / 租户 / 运行控制（46 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/platform/MODULE.md` | A 域边界、端口、任务、测试命令、复核人 | A · 平台 | A-01~A-08 |
| `src/pyknora/platform/adapters/authz.py` | AuthzPort | A · 端口实现 | A-02~A-04 |
| `src/pyknora/platform/adapters/model_config.py` | ModelConfigPort | A · 端口实现 | A-02~A-04 |
| `src/pyknora/platform/adapters/run.py` | RunPort | A · 端口实现 | A-02~A-04 |
| `src/pyknora/platform/adapters/tests/.gitkeep` | 空目录占位 | A · 端口实现 | A-02~A-04 |
| `src/pyknora/platform/identity/README.md` | 切片职责与依赖 | A · M1 | A-02 |
| `src/pyknora/platform/identity/api.py` | HTTP 控制器：/auth/* | A · M1 | A-02 |
| `src/pyknora/platform/identity/models.py` | 本切片表定义 | A · M1 | A-02 |
| `src/pyknora/platform/identity/repository.py` | users/auth_sessions 读写 | A · M1 | A-02 |
| `src/pyknora/platform/identity/service.py` | 登录、登出、会话生命周期 | A · M1 | A-02 |
| `src/pyknora/platform/identity/tests/conftest.py` | 切片夹具 | A · M1 | A-02 |
| `src/pyknora/platform/identity/tests/test_login.py` | 成功、失败、会话建立 | A · M1 | A-02 |
| `src/pyknora/platform/identity/tests/test_session_csrf.py` | 轮换、过期、CSRF 拒绝 | A · M1 | A-02 |
| `src/pyknora/platform/model_config/README.md` | 切片说明：模型配置 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/api.py` | /model-configs 与 probe/activation | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/crypto.py` | 信封加密调用适配 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/models.py` | 本切片表定义 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/repository.py` | model_configs 读写 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/service.py` | 配置版本、探测指纹、启用规则 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/tests/conftest.py` | 测试夹具 | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/tests/test_config_versions.py` | 单测：test_config_versions | A · M2 配置 | A-03 |
| `src/pyknora/platform/model_config/tests/test_probe_activation.py` | 单测：test_probe_activation | A · M2 配置 | A-03 |
| `src/pyknora/platform/ops/README.md` | 切片说明：运维 | A · 运维 | A-07/A-08 |
| `src/pyknora/platform/ops/api.py` | 运维入口 | A · 运维 | A-07/A-08 |
| `src/pyknora/platform/ops/service.py` | 最小必要运维动作 | A · 运维 | A-07/A-08 |
| `src/pyknora/platform/ops/tests/.gitkeep` | 空目录占位 | A · 运维 | A-07/A-08 |
| `src/pyknora/platform/router.py` | 域路由汇总 | A · 平台 | A-01~A-08 |
| `src/pyknora/platform/runtime_control/README.md` | 切片说明：运行控制 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/api.py` | /runs、/audit-events、cancel | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/cancellation.py` | LISTEN/NOTIFY 与补读 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/models.py` | 本切片表定义 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/repository.py` | runs/audit_events 读写 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/service.py` | 唯一终态、限额、取消意图 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/tests/conftest.py` | 测试夹具 | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/tests/test_cancel_notify.py` | 单测：test_cancel_notify | A · M7 | A-04 |
| `src/pyknora/platform/runtime_control/tests/test_run_terminal_state.py` | 单测：test_run_terminal_state | A · M7 | A-04 |
| `src/pyknora/platform/tenancy/README.md` | 切片说明：工作区与授权 | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/api.py` | /workspaces、成员与 grants | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/models.py` | 本切片表定义 | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/repository.py` | members/kb_access 读写 | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/service.py` | 角色与授权矩阵 | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/tests/conftest.py` | 测试夹具 | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/tests/test_kb_grants.py` | 单测：test_kb_grants | A · M1 | A-02 |
| `src/pyknora/platform/tenancy/tests/test_membership.py` | 单测：test_membership | A · M1 | A-02 |
| `src/pyknora/platform/tests/conftest.py` | 测试夹具 | A · 平台 | A-01~A-08 |
| `src/pyknora/platform/tests/test_cross_slice_permissions.py` | 单测：test_cross_slice_permissions | A · 平台 | A-01~A-08 |

### 3.5 B · 知识资产 / 入库 / 迁移（47 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/knowledge/MODULE.md` | B 域边界、端口、任务、测试命令 | B · 入库 | B-01~B-08 |
| `src/pyknora/knowledge/adapters/content_maintenance.py` | ContentMaintenance | B · 端口实现 | B-04 |
| `src/pyknora/knowledge/adapters/content_reader.py` | ContentReader | B · 端口实现 | B-04 |
| `src/pyknora/knowledge/adapters/ingest_task.py` | 入库任务投递（Procrastinate JobPayloadV1） | B · 端口实现 | B-04 |
| `src/pyknora/knowledge/adapters/tests/.gitkeep` | 空目录占位 | B · 端口实现 | B-04 |
| `src/pyknora/knowledge/catalog/README.md` | 切片说明：知识库 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/catalog/api.py` | /knowledge-bases | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/catalog/models.py` | 本切片表定义 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/catalog/repository.py` | knowledge_bases 读写 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/catalog/service.py` | 创建/编辑/删除协调 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/catalog/tests/.gitkeep` | 空目录占位 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/README.md` | 切片说明：文档与版本 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/api.py` | 上传、列表、状态、批量、下载 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/models.py` | 本切片表定义 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/repository.py` | documents/versions 读写 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/service.py` | 状态机与覆盖更新 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/documents/tests/.gitkeep` | 空目录占位 | B · M3 | B-02/B-05 |
| `src/pyknora/knowledge/ingestion/README.md` | 切片说明：入库流水线 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/ocr/client.py` | OCR 请求、超时、错误分类 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/ocr/tests/.gitkeep` | 空目录占位 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/detect.py` | 扩展名/真实类型/空文件校验 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/docx.py` | DOCX 章节路径 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/html.py` | HTML/网页正文清洗 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/pdf.py` | PDF 文本层与页号 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/tests/.gitkeep` | 空目录占位 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/parsers/text.py` | TXT 行号锚点 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/pipeline.py` | 单次尝试的流程编排 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/publisher.py` | 双索引就绪后原子切换版本 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/tests/.gitkeep` | 空目录占位 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/ingestion/worker_tasks.py` | Procrastinate 任务定义 | B · M4 | B-03/B-04 |
| `src/pyknora/knowledge/migration/README.md` | 切片说明：迁移 | B · M8 | B-07 |
| `src/pyknora/knowledge/migration/apply.py` | 幂等导入 | B · M8 | B-07 |
| `src/pyknora/knowledge/migration/cli.py` | 迁移命令入口 | B · M8 | B-07 |
| `src/pyknora/knowledge/migration/plan.py` | 源端清单与差异报告 | B · M8 | B-07 |
| `src/pyknora/knowledge/migration/tests/.gitkeep` | 空目录占位 | B · M8 | B-07 |
| `src/pyknora/knowledge/migration/verify.py` | 计数、哈希、角色、抽样问答 | B · M8 | B-07 |
| `src/pyknora/knowledge/router.py` | 域路由汇总 | B · 入库 | B-01~B-08 |
| `src/pyknora/knowledge/tests/conftest.py` | 测试夹具 | B · 入库 | B-01~B-08 |
| `src/pyknora/knowledge/tests/test_lifecycle_publish.py` | 单测：test_lifecycle_publish | B · 入库 | B-01~B-08 |
| `src/pyknora/knowledge/url_import/README.md` | 切片说明：URL 导入 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/api.py` | /url-imports 与 confirmation | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/fetcher.py` | 抓取、重定向复核、归档 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/models.py` | 本切片表定义 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/policy.py` | 白名单、robots、许可、出站 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/repository.py` | url_imports 读写 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/service.py` | 状态机与人工确认 | B · M4 | B-06 |
| `src/pyknora/knowledge/url_import/tests/.gitkeep` | 空目录占位 | B · M4 | B-06 |

### 3.6 C · 模型 / 检索 / 问答（39 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/rag/MODULE.md` | C 域边界、端口、任务、测试命令 | C · 问答 | C-01~C-07 |
| `src/pyknora/rag/adapters/chat_scope.py` | ChatScopePort | C · 端口实现 | C-03~C-05 |
| `src/pyknora/rag/adapters/index_write.py` | IndexWritePort 装配 | C · 端口实现 | C-03~C-05 |
| `src/pyknora/rag/adapters/model_provider.py` | ModelProviderPort | C · 端口实现 | C-03~C-05 |
| `src/pyknora/rag/adapters/retrieval.py` | RetrievalPort 装配 | C · 端口实现 | C-03~C-05 |
| `src/pyknora/rag/adapters/tests/.gitkeep` | 空目录占位 | C · 端口实现 | C-03~C-05 |
| `src/pyknora/rag/citations/README.md` | 切片说明：引用 | C · M6 | C-05 |
| `src/pyknora/rag/citations/api.py` | /citations/{id} | C · M6 | C-05 |
| `src/pyknora/rag/citations/repository.py` | citation_bindings 读写 | C · M6 | C-05 |
| `src/pyknora/rag/citations/service.py` | 编号绑定与失效处理 | C · M6 | C-05 |
| `src/pyknora/rag/citations/tests/.gitkeep` | 空目录占位 | C · M6 | C-05 |
| `src/pyknora/rag/providers/README.md` | 切片说明：模型适配 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/chat.py` | LangChain 聊天流与关闭 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/embeddings.py` | 批量、维度、顺序校验 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/errors.py` | 超时/限流/鉴权归一 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/probe.py` | 三类真实探测 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/rerank.py` | 候选身份与有限评分 | C · M2 推理 | C-02 |
| `src/pyknora/rag/providers/tests/.gitkeep` | 空目录占位 | C · M2 推理 | C-02 |
| `src/pyknora/rag/qa/README.md` | 切片说明：问答 | C · M6 | C-04 |
| `src/pyknora/rag/qa/api.py` | /chat-sessions、message-streams | C · M6 | C-04 |
| `src/pyknora/rag/qa/cancellation.py` | 取消传播与部分内容保留 | C · M6 | C-04 |
| `src/pyknora/rag/qa/graph.py` | LangGraph 图定义 | C · M6 | C-04 |
| `src/pyknora/rag/qa/models.py` | 本切片表定义 | C · M6 | C-04 |
| `src/pyknora/rag/qa/nodes.py` | 改写/检索/判断/生成节点 | C · M6 | C-04 |
| `src/pyknora/rag/qa/repository.py` | chat_sessions/chat_messages 读写 | C · M6 | C-04 |
| `src/pyknora/rag/qa/service.py` | 会话与消息编排 | C · M6 | C-04 |
| `src/pyknora/rag/qa/sse.py` | 事件序列与终态 | C · M6 | C-04 |
| `src/pyknora/rag/qa/tests/.gitkeep` | 空目录占位 | C · M6 | C-04 |
| `src/pyknora/rag/retrieval/README.md` | 切片说明：检索 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/ddl.sql` | 检索表/索引 DDL 参考 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/fusion.py` | 候选去重与融合 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/index_writer.py` | IndexWritePort 实现 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/keyword.py` | Jieba + tsvector/GIN | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/service.py` | RetrievalPort 实现 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/tests/.gitkeep` | 空目录占位 | C · M5 | C-03 |
| `src/pyknora/rag/retrieval/vector.py` | pgvector 余弦检索 | C · M5 | C-03 |
| `src/pyknora/rag/router.py` | 域路由汇总 | C · 问答 | C-01~C-07 |
| `src/pyknora/rag/tests/conftest.py` | 测试夹具 | C · 问答 | C-01~C-07 |
| `src/pyknora/rag/tests/test_qa_citation_flow.py` | 单测：test_qa_citation_flow | C · 问答 | C-01~C-07 |

### 3.7 D · 识别质量 / 评测（20 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/quality/MODULE.md` | D 域边界、端口、任务、测试命令 | D · 质量 | D-01~D-07 |
| `src/pyknora/quality/evaluation/README.md` | 切片说明：评测 | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/cli.py` | 评测命令入口 | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/datasets/.gitkeep` | 空目录占位 | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/metrics.py` | Recall@K、引用、拒答、TTFT | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/report.py` | EvalReport 与失败明细 | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/runner.py` | 按场景执行 REST/SSE | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/evaluation/tests/.gitkeep` | 空目录占位 | D · M8 评测 | D-05/D-07 |
| `src/pyknora/quality/review/README.md` | 切片说明：质量复核 | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/review/adapters.py` | PageQualityPort 实现 | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/review/ocr_review.py` | 初检：PASS/FALLBACK/SKIP_BLANK | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/review/policy.py` | 按文档类型的阈值与版本 | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/review/tests/.gitkeep` | 空目录占位 | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/review/vision_review.py` | 复核：PASS/REJECT | D · M4 质量 | D-03/D-04 |
| `src/pyknora/quality/tests/conftest.py` | 测试夹具 | D · 质量 | D-01~D-07 |
| `src/pyknora/quality/tests/test_review_paths.py` | 单测：test_review_paths | D · 质量 | D-01~D-07 |
| `src/pyknora/quality/vision/README.md` | 切片说明：多模态 | D · M4 多模态 | D-02 |
| `src/pyknora/quality/vision/adapter.py` | VisionPort 实现 | D · M4 多模态 | D-02 |
| `src/pyknora/quality/vision/egress.py` | 租户出站与页图最小化 | D · M4 多模态 | D-02 |
| `src/pyknora/quality/vision/tests/.gitkeep` | 空目录占位 | D · M4 多模态 | D-02 |

### 3.8 装配层 app（7 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/app/container.py` | 端口实现注入（真实/Fake） | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/error_handlers.py` | DomainError→HTTP/SSE | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/health.py` | live/ready 探针 | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/main.py` | 应用工厂与生命周期 | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/routers.py` | 汇总四域路由 | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/tests/conftest.py` | 测试夹具 | A · 装配层 | A-01~A-06 |
| `src/pyknora/app/tests/test_app_boot.py` | 单测：test_app_boot | A · 装配层 | A-01~A-06 |

### 3.9 装配层 worker（5 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/worker/app.py` | Worker 应用入口 | B · 装配层 | B-04/B-07 |
| `src/pyknora/worker/registry.py` | 按配置注册任务实现 | B · 装配层 | B-04/B-07 |
| `src/pyknora/worker/tasks.py` | 汇总各域任务定义 | B · 装配层 | B-04/B-07 |
| `src/pyknora/worker/tests/conftest.py` | 测试夹具 | B · 装配层 | B-04/B-07 |
| `src/pyknora/worker/tests/test_task_registry.py` | 单测：test_task_registry | B · 装配层 | B-04/B-07 |

### 3.10 开发支撑 devtools（12 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `src/pyknora/devtools/README.md` | 使用范围、禁止进入生产的校验 | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/authz.py` | AuthzPort Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/content_reader.py` | 已发布内容 Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/model_provider.py` | 聊天/Embedding/Rerank Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/quality.py` | 审核决策 Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/runs.py` | 运行/审计 Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/fakes/vision.py` | 多模态候选 Fake | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/seeds/chat.py` | 会话/消息/引用种子 | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/seeds/documents.py` | 文档/版本/切片/页质量种子 | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/seeds/tenants.py` | 双租户、三角色、跨租户角色种子 | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/tests/test_fake_port_contracts.py` | 单测：test_fake_port_contracts | D · 测试资产 | D-01/D-04 |
| `src/pyknora/devtools/tests/test_seed_invariants.py` | 单测：test_seed_invariants | D · 测试资产 | D-01/D-04 |

### 3.11 数据库迁移（3 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `migrations/env.py` | 统一 metadata 入口，导入各域 models | A · 迁移入口 | A-01 |
| `migrations/script.py.mako` | 迁移模板 | A · 迁移入口 | A-01 |
| `migrations/versions/.gitkeep` | 空目录占位 | A · 迁移入口 | A-01 |

### 3.12 集成与场景（21 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `integration-tests/README.md` | 场景清单、拉起方式、门禁口径 | D · 集成入口 | D-06 |
| `integration-tests/conftest.py` | 登录、建租户、上传、SSE 消费夹具 | D · 集成入口 | D-06 |
| `integration-tests/contract/test_job_payload.py` | 单测：test_job_payload | D · 契约回归 | D-01/D-05 |
| `integration-tests/contract/test_openapi_snapshot.py` | 单测：test_openapi_snapshot | D · 契约回归 | D-01/D-05 |
| `integration-tests/contract/test_sse_event_order.py` | 单测：test_sse_event_order | D · 契约回归 | D-01/D-05 |
| `integration-tests/scenarios/s01_tenant_isolation/README.md` | 场景目标与验收编号 | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s01_tenant_isolation/test_cross_tenant_access.py` | 单测：test_cross_tenant_access | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s02_file_ingest_publish/README.md` | 切片说明：s02_file_ingest_publish | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s02_file_ingest_publish/test_ingest_publish_overwrite.py` | 单测：test_ingest_publish_overwrite | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s03_ocr_fallback_review/README.md` | 切片说明：s03_ocr_fallback_review | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s03_ocr_fallback_review/test_ocr_fallback_review.py` | 单测：test_ocr_fallback_review | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s04_url_import_compliance/README.md` | 切片说明：s04_url_import_compliance | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s04_url_import_compliance/test_url_policy_archive.py` | 单测：test_url_policy_archive | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s05_hybrid_qa_citation/README.md` | 切片说明：s05_hybrid_qa_citation | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s05_hybrid_qa_citation/test_hybrid_qa_citations.py` | 单测：test_hybrid_qa_citations | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s06_cancel_limits_audit/README.md` | 切片说明：s06_cancel_limits_audit | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s06_cancel_limits_audit/test_cancel_limits_audit.py` | 单测：test_cancel_limits_audit | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s07_model_config_probe/README.md` | 切片说明：s07_model_config_probe | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s07_model_config_probe/test_model_probe_isolation.py` | 单测：test_model_probe_isolation | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s08_migration_eval/README.md` | 切片说明：s08_migration_eval | D · 场景集成 | D-06 |
| `integration-tests/scenarios/s08_migration_eval/test_migration_eval_gate.py` | 单测：test_migration_eval_gate | D · 场景集成 | D-06 |

### 3.13 测试资产 test-fixtures / mocks（12 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `mocks/README.md` | 与真实端口同构的响应/错误约定 | D · 外部服务替身 | D-01/D-02/D-04 |
| `mocks/deepseek/.gitkeep` | 空目录占位 | D · 外部服务替身 | D-01/D-02/D-04 |
| `mocks/embeddings/.gitkeep` | 空目录占位 | D · 外部服务替身 | D-01/D-02/D-04 |
| `mocks/ocr/.gitkeep` | 空目录占位 | D · 外部服务替身 | D-01/D-02/D-04 |
| `mocks/rerank/.gitkeep` | 空目录占位 | D · 外部服务替身 | D-01/D-02/D-04 |
| `mocks/vision/.gitkeep` | 空目录占位 | D · 外部服务替身 | D-01/D-02/D-04 |
| `test-fixtures/README.md` | 许可、脱敏、版本与更新负责人 | D · 测试数据 | D-01/D-04 |
| `test-fixtures/documents/.gitkeep` | 空目录占位 | D · 测试数据 | D-01/D-04 |
| `test-fixtures/eval/.gitkeep` | 空目录占位 | D · 测试数据 | D-01/D-04 |
| `test-fixtures/migration/.gitkeep` | 空目录占位 | D · 测试数据 | D-01/D-04 |
| `test-fixtures/tenants/.gitkeep` | 空目录占位 | D · 测试数据 | D-01/D-04 |
| `test-fixtures/web/.gitkeep` | 空目录占位 | D · 测试数据 | D-01/D-04 |

### 3.14 部署与脚本（13 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `docker/Dockerfile.api` | API 镜像 | A · 部署 | A-06/A-08 |
| `docker/Dockerfile.worker` | Worker 镜像 | A · 部署 | A-06/A-08 |
| `docker/docker-compose.test.yml` | 集成测试依赖：pgvector/nginx/mocks | A · 部署 | A-06/A-08 |
| `docker/docker-compose.yml` | 生产形态：nginx/api/worker/db | A · 部署 | A-06/A-08 |
| `docker/nginx/nginx.conf` | TLS、REST、SSE 关闭缓冲 | A · 部署 | A-06/A-08 |
| `scripts/bootstrap.ps1` | 安装依赖、生成 .env、初始化库 | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/dev-api.ps1` | 启动 API | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/dev-worker.ps1` | 启动 Worker | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/eval.ps1` | 离线评测入口 | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/lint.ps1` | Ruff + import-linter | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/migrate.ps1` | 迁移执行与合并检查 | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/seed.ps1` | 写入双租户种子 | A/D · 脚本 | A-01/A-06/D-05 |
| `scripts/test.ps1` | test-<域> 分发 | A/D · 脚本 | A-01/A-06/D-05 |

### 3.15 文档（21 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `docs/Day01/01-需求复盘.md` | 原始资料：P0 需求复盘 | 原始资料（只读） | — |
| `docs/Day01/02-用户故事 .md` | 原始资料：P0 用户故事 | 原始资料（只读） | — |
| `docs/Day01/03-系统架构.md` | 原始资料：系统架构 | 原始资料（只读） | — |
| `docs/Day01/04-任务分解.md` | 原始资料：任务分解 | 原始资料（只读） | — |
| `docs/Day01/05-技术决策记录.md` | 原始资料：技术决策记录 | 原始资料（只读） | — |
| `docs/Day01/06-AI协作记录.md` | 原始资料：AI 协作记录 | 原始资料（只读） | — |
| `docs/FILE_MAP.md` | 本文件：逐文件结构说明 | 文档 | — |
| `docs/adr/0000-template.md` | ADR 模板 | 文档 · 决策 | — |
| `docs/adr/0001-modular-monolith.md` | 为何不是微服务/任务 DAG | 文档 · 决策 | — |
| `docs/adr/0002-contract-first.md` | 契约冻结与变更流程 | 文档 · 决策 | — |
| `docs/adr/0003-db-ownership.md` | 单库多域与无跨域外键 | 文档 · 决策 | — |
| `docs/api/errors.md` | 错误码与可重试性 | 文档 · 接口 | — |
| `docs/api/rest.md` | REST 路径与权限总表 | 文档 · 接口 | — |
| `docs/api/sse.md` | SSE 事件与取消语义 | 文档 · 接口 | — |
| `docs/architecture/data-ownership.md` | 表归属、跨域端口读写边界 | 文档 · 架构 | — |
| `docs/architecture/module-map.md` | M1–M8 与四域/任务的映射 | 文档 · 架构 | — |
| `docs/architecture/overview.md` | 模块化单体 + Worker 拓扑 | 文档 · 架构 | — |
| `docs/contracts/01-统一接口契约.md` | 接口契约 p0.1（路径/错误码/SSE/端口） | 契约 · p0.1 | A-01/B-01/C-01/D-01 |
| `docs/contracts/02-统一数据与字段规范.md` | 字段规范 p0.1（字段/枚举/表） | 契约 · p0.1 | A-01/B-01/C-01/D-01 |
| `docs/contracts/README.md` | 契约副本说明与权威顺序 | 契约 · p0.1 | A-01/B-01/C-01/D-01 |
| `docs/modules/README.md` | 各域 MODULE 索引 | 文档 · 索引 | — |

### 3.16 CI 与治理（8 个文件）

| 文件 | 用途 | 域/模块 | 任务 |
| --- | --- | --- | --- |
| `.github/CODEOWNERS` | 目录级复核人，自动指派 | D/A · 治理 | — |
| `.github/workflows/ci-contracts.yml` | 契约校验；触发全模块契约回归 | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-integration.yml` | 场景集成测试（compose） | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-knowledge.yml` | B 域单测 + 解析样例 | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-platform.yml` | A 域单测 + 结构门禁 | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-quality.yml` | D 域单测 + 评测门禁 | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-rag.yml` | C 域单测 + 检索阈值样例 | D · CI | D-01/D-05/D-07 |
| `.github/workflows/ci-release.yml` | 同一候选版本七项上线门槛 | D · CI | D-01/D-05/D-07 |

## 4. 命名约定

- `api.py` 控制器、`service.py` 编排、`repository.py` 持久化、`models.py` 表定义、`tests/` 单测。
- `adapters/` 放本域对外端口实现；跨域只经 `contracts/ports.py`。
- `README.md` 说明切片职责；`MODULE.md` 是域边界、端口、任务与验收的权威说明。
- `contracts/` 只放 DTO/枚举/端口，不放业务实现。

## 5. 不计入说明的文件

- `.git/`、`.venv/`、`dist/`、`__pycache__/`、`.pytest_cache/`、`.ruff_cache/`：版本库或构建缓存。
- `docs/Day01/`：原始需求与架构资料（只读），列在“文档”组但不对应开发任务。
