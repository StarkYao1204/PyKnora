# PyKnora

面向个人与企业的多租户、多角色可信 RAG 系统（P0）。工作区即租户与数据隔离边界；内容贡献者在授权知识库上传文档或合规导入 URL；知识使用者在授权知识库中多轮问答并获得可核验的原文引用。

> 协作方式：**不按人分模块**。小组一次共同开发一个功能/模块（具体做哪个由小组商定），
> 目录按系统架构的模块划分，人人可以在当前模块内认领不同层的实现。
> 详见 [docs/COLLABORATION.md](docs/COLLABORATION.md)。

## 项目定位

- **形态**：模块化单体 API + 独立异步 Worker；单机 Docker Compose + Nginx；Web 端为独立开发的 Vue 3 客户端，经 REST/SSE 接入。
- **P0 主线**：建租户 → 配模型 → 建知识库 → 上传/导入 → 入库发布 → 混合检索问答（SSE + 引用）→ 取消/限额/审计 → 迁移与离线评测门禁。
- **约束**：模块之间互不 import，只通过 `contracts/` 的 DTO 与 Protocol 端口协作；跨模块数据库只存 ID，不做外键。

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

## 代码怎么组织

```text
src/pyknora/
├── app/        装配层：应用工厂、容器、路由自动挂载（不写业务）
├── modules/    业务模块，一个目录对应系统架构的一个模块（M1–M8）
│   ├── identity/    M1 身份与租户隔离       ├── knowledge/   M3 知识库与文档生命周期
│   ├── models/      M2 模型配置与推理网关   ├── ingestion/   M4 采集与解析入库
│   ├── retrieval/   M5 混合检索与来源定位   ├── qa/          M6 可信问答与引用核验
│   ├── runtime/     M7 运行控制与安全审计   └── migration/ + evaluation/   M8
├── contracts/  跨模块共享的数据类型与端口，按模块一个文件
├── shared/     基础设施（db / security / web / observability），无业务规则
└── devtools/   测试支撑（Fake、种子、Mock、测试客户端），禁止进入生产
```

依赖方向单向：`app → modules → contracts/shared`；由 import-linter 强制（`uv run lint-imports`）。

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
uv sync                                            # 安装依赖（Python 3.13.7）
uv run pytest -q                                   # 全部测试
uv run uvicorn pyknora.app.main:app --reload       # 本地启动 API

# 带数据库的完整环境
Copy-Item .env.example .env
docker compose -f docker/docker-compose.test.yml up -d
make migrate && make seed
```

常用命令见 `Makefile`；PowerShell 版本见 `scripts/*.ps1`。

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

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 开发说明：结构、模块模板、怎么开发与验证一个模块 |
| [docs/COLLABORATION.md](docs/COLLABORATION.md) | 代码协作规范：分支、PR、冲突处理、接口统一流程 |
| [docs/architecture/overview.md](docs/architecture/overview.md) | 系统架构（M1–M8、流程、权限矩阵、验收门槛） |
| [docs/contracts/01-统一接口契约.md](docs/contracts/01-统一接口契约.md) | 统一接口契约（路径、错误码、端口） |
| [docs/contracts/02-统一数据与字段规范.md](docs/contracts/02-统一数据与字段规范.md) | 统一数据与字段规范（字段、枚举、表） |
| [docs/adr/](docs/adr/) | 架构决策记录 |
