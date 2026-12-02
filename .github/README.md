# PyKnora

面向个人与企业的多租户、多角色可信 RAG 系统（P0）。工作区即租户与数据隔离边界；内容贡献者在授权知识库上传文档或合规导入 URL；知识使用者在授权知识库中多轮问答并获得可核验的原文引用。

## 项目定位

- **形态**：模块化单体 API + 独立异步 Worker；单机 Docker Compose + Nginx；Web 端为独立开发的 Vue 3 客户端，经 REST/SSE 接入。
- **P0 主线**：建租户 → 配模型 → 建知识库 → 上传/导入 → 入库发布 → 混合检索问答（SSE + 引用）→ 取消/限额/审计 → 迁移与离线评测门禁。
- **约束**：四域并行开发，跨域只通过 `contracts/` 的 DTO 与 Protocol 端口交互；跨域数据库只存 ID，不做外键。

## 技术栈（定稿）

| 层 | 选型 |
| --- | --- |
| 前端 | Vue 3 + TypeScript + Vite（独立开发，经接口接入） |
| 后端 | Python + FastAPI + Pydantic + Uvicorn（HTTPS REST/SSE） |
| 编排 | LangGraph `StateGraph`（API 进程内）；LangChain + `langchain-deepseek` |
| 数据 | PostgreSQL + pgvector；Jieba + `tsvector`/GIN；Procrastinate |
| 解析 | PDFium（`pypdfium2`）、`python-docx`、Trafilatura |
| 云模型 | 云 OCR、云多模态、云 Embedding、云 Rerank（独立异步 HTTPS） |
| 安全 | 服务端会话（PostgreSQL）、CSRF、AES-GCM 信封加密、字段白名单审计 |
| 部署 | Docker Compose + Nginx（SSE 关闭缓冲）、私有原件持久卷 |

## 四域索引

| 域 | 目录 | 负责模块 | 主要能力 |
| --- | --- | --- | --- |
| **A · 平台** | [`platform`](src/pyknora/platform/MODULE.md) | M1 身份租户、M2 模型配置、M7 运行控制 | 登录/会话/CSRF、三角色与库授权、三类模型配置与探测、运行终态与取消、审计 |
| **B · 入库** | [`knowledge`](src/pyknora/knowledge/MODULE.md) | M3 知识资产、M4 入库、M8 迁移 | 知识库与文档生命周期、五格式解析、OCR 降级、双索引发布、URL 导入、WeKnora 迁移 |
| **C · 问答** | [`rag`](src/pyknora/rag/MODULE.md) | M2 推理、M5 检索、M6 问答 | `stream_chat`/`embed_texts`/`rerank`、`hybrid_search`、LangGraph 问答、SSE、引用 |
| **D · 质量** | [`quality`](src/pyknora/quality/MODULE.md) | M4 识别质量、M8 评测 | 多模态复核、OCR 初检、离线评测与七项上线门禁 |

共享与装配层：

| 层 | 目录 | 职责 |
| --- | --- | --- |
| 契约（冻结区） | [`contracts`](src/pyknora/contracts/README.md) | DTO、枚举、错误码、SSE、12 个跨域端口（p0.1） |
| 共享基础设施（半冻结） | [`shared`](src/pyknora/shared/README.md) | db / security / observability / storage / web / testing |
| 装配 | [`app`](src/pyknora/app/main.py)、[`worker`](src/pyknora/worker/app.py) | FastAPI 工厂与依赖注入、Procrastinate Worker |
| 开发支撑 | [`devtools`](src/pyknora/devtools/README.md) | 端口 Fake、双租户三角色种子 |
| 集成与门禁 | [`integration-tests`](integration-tests/README.md) | 契约回归 + s01–s08 + 七项门槛 |
| 测试资产 | [`test-fixtures`](test-fixtures/README.md)、[`mocks`](mocks/README.md) | 版本化测试数据与外部服务替身 |

## P0 功能与负责人

| 需求 | 用户可感知能力 | 负责人 | 任务 | 场景 |
| --- | --- | --- | --- | --- |
| FR-001 | 登录、工作区隔离、三角色 | A（C 协作） | `A-02`、`A-07` | s01 |
| FR-002 | 工作区独立配置聊天/向量/重排模型 | A + C | `A-03`、`A-05`、`C-02` | s07 |
| FR-003 | 知识库与文档管理、覆盖更新 | B | `B-02`、`B-04`、`B-05` | s02 |
| FR-004 | 五格式上传、OCR、状态与重试 | B + D | `B-03`、`B-04`、`D-02`、`D-03` | s02、s03 |
| FR-005 | 单 URL 导入与来源归档 | B | `B-06` | s04 |
| FR-006 | 混合检索、过滤与来源定位 | C | `C-03` | s05 |
| FR-007 | 多轮流式问答、拒答、引用 | C | `C-04`、`C-05` | s05、s06 |
| FR-008 | 执行上限、取消、运行记录与审计 | A（C 协作） | `A-04`、`C-06` | s06 |
| 专项 | OCR 降级与二次审核 | D（B 接入） | `D-02`~`D-04` | s03 |
| 专项 | WeKnora 存量迁移 | B | `B-07` | s08 |
| 专项 | 离线评测与上线门禁 | D | `D-05`、`D-07` | s08 |

> 每项任务的功能点、接口、文件落点与验收证据见团队资料目录《PyKnora_P0_任务拆解与四人开发指南.md》；目录对照见 [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) §7。

## 接口与关键状态

- **基础路径** `/api/v1`；成功 `{data, request_id}`；错误 `{error, request_id}`；`202` 表示已登记、查任务详情。
- **角色**：`WORKSPACE_ADMIN`（ADM）、`CONTRIBUTOR`（CON）、`KNOWLEDGE_USER`（USE）；库授权 `READ/WRITE/MANAGE`。
- **文档版本状态**（`VersionStatus`）：`QUEUED` 排队、`PARSING` 解析中、`READY` 曾完整发布、`FAILED` 解析失败。
- **运行终态**（`RunStatus`）：`RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT`，条件更新保证唯一。
- **SSE**：`run.started` → `answer.delta`* → `answer.citation`* → (`run.error`?) → `run.finished`；`answer_kind = ANSWER/REFUSAL/PARTIAL/NONE`。
- **发布**：向量与关键词双索引就绪才切换 `active_version_id`；旧版自切换起失效。
- **越权**：跨租户资源统一 `403 FORBIDDEN`（`AC-01.3`）；同租户缺失 404；失效引用 410。

## 快速开始

```powershell
# 1. 安装依赖（uv）
uv sync

# 2. 准备运行配置
Copy-Item .env.example .env

# 3. 启动本地依赖（pgvector / nginx / mocks）
docker compose -f docker/docker-compose.test.yml up -d

# 4. 初始化数据库
make migrate

# 5. 写入双租户种子
make seed

# 6. 启动 API 与 Worker
.\scripts\dev-api.ps1
.\scripts\dev-worker.ps1
```

测试：

```powershell
make test-platform    # A 域
make test-knowledge   # B 域
make test-rag         # C 域
make test-quality     # D 域
make test-integration # 场景集成（需 compose 依赖）
make lint             # ruff + import-linter
```

## 七项上线门槛

| 指标 | 基线 |
| --- | --- |
| 非 AI CRUD P95 | `< 500 ms`（20 并发） |
| 混合检索 P95 | `< 1 s`（10 万 Chunk） |
| 问答首 Token P95 | `< 3 s` |
| 支持文件入库成功率 | `≥ 98%` |
| 回答引用准确率 | `≥ 95%` |
| 无答案拒答准确率 | `≥ 90%` |
| 越权安全回归拦截率 | `100%` |

另验收 `AC-09.1/09.2`：点击停止后 1 秒内停止新增文字、保留已输出内容、状态 `CANCELLED`、终止后台生成。

## 开发约定

1. **依赖方向**：`app / worker → 四域 → contracts / shared`，四域互不 import；由 `import-linter` 在 CI 强制。
2. **跨域调用**：只认 `contracts/ports.py` 的 Protocol，实现由 `app/container.py` 注入；单测一律用 `devtools/fakes`。
3. **切片结构**：`api.py / service.py / repository.py / models.py / README.md / tests/`。
4. **契约变更**：先提案与影响域，再同步调用方、Fake、样例与 `integration-tests/contract`，破坏性变更升版本并记入 `CHANGELOG.md`。
5. **迁移编号**：A `0001–0099`，B `0100–0199`，C `0200–0299`；跨域只存 ID。
6. **测试资产**：`test-fixtures/**`、`mocks/**` 只读版本化，由 D 维护。

## 文档索引

- [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) —— 目录结构、依赖规则、测试策略、并行分工
- [docs/architecture/overview.md](docs/architecture/overview.md) —— 系统架构定稿
- [docs/architecture/module-map.md](docs/architecture/module-map.md) —— M1–M8 映射与端口
- [docs/architecture/data-ownership.md](docs/architecture/data-ownership.md) —— 表归属与跨域读写
- [docs/FILE_MAP.md](docs/FILE_MAP.md) —— 逐文件用途、所属域与任务对照
- [docs/contracts/01-统一接口契约.md](docs/contracts/01-统一接口契约.md) —— 契约 p0.1（唯一依据）
- [docs/contracts/02-统一数据与字段规范.md](docs/contracts/02-统一数据与字段规范.md) —— 字段、枚举与表结构
- [docs/api/rest.md](docs/api/rest.md)、[sse.md](docs/api/sse.md)、[errors.md](docs/api/errors.md)
- [CHANGELOG.md](CHANGELOG.md) —— 契约版本与边界变更

## P0 节奏

| 阶段 | 范围 | 产出 |
| --- | --- | --- |
| 阶段 1 · 契约冻结 | 契约、Mock、种子、CI | `contracts/` p0.1、Fake、种子、测试资产 |
| 阶段 2 · 基础实现 | 四域基础功能 + 单测 | 跨域全用 Fake |
| 阶段 3–4 · 闭环与联调 | 第一波闭环、第二波联调 | 逐场景点亮 s01–s08 |
| 阶段 5 · 候选发布 | 发布门禁 | 同一候选版本七项上线门槛 |
