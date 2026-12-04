# PyKnora

面向个人与团队的**单工作区、两角色**可信 RAG 系统：管理员维护知识库与成员，普通用户上传并检索自己的文档；问答只依据授权证据生成，回答带可核验引用。

> 协作方式见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)；架构取舍见 [docs/adr/](docs/adr/)；动手前想跑通全流程看 [docs/FRONTEND-INTEGRATION.md](docs/FRONTEND-INTEGRATION.md)。

## 形态与主线

- **部署**：Docker Compose + Nginx；API 单进程（进程内取消），Worker 独立进程；Redis 只做消息通道，PostgreSQL 是唯一事实来源。
- **主线**：注册/审核 → 登录 → 配模型 → 建知识库 → 上传 → 后台入库 → 轮询 → 混合检索 → 流式问答（引用校验）→ 取消。
- **权限**：一个账号只属一个工作区；`WORKSPACE_ADMIN` 拥有全部权限，`USER` 可上传与检索，但**只能看到自己上传的文档**。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.13 + FastAPI + Pydantic + Uvicorn（REST / SSE） |
| 数据 | SQLAlchemy 2.0 async + Alembic；PostgreSQL 17 + pgvector；Jieba + `tsvector`/GIN |
| 异步任务 | Celery + Redis broker（任务状态仍落 PostgreSQL；内置 beat 巡检） |
| 解析 | PDFium（`pypdfium2`）、`python-docx`、Trafilatura；本地 **RapidOCR** + Pillow；多模态走 OpenAI 兼容模型 |
| 模型 | OpenAI 兼容 Chat / Embedding / Rerank / Vision；未配置时用内置离线替身 |
| 安全 | HttpOnly 服务端会话（库中只存令牌摘要）、CSRF 双提交、AES-GCM 信封加密、审计字段白名单 |
| 前端 | `frontend/` 独立前端工程：Vue 3 + TypeScript + Vite，经 REST/SSE 接入；构建产物由 nginx 托管 |

## 代码结构

```text
src/pyknora/
├── app/         装配层：应用工厂、容器、路由自动挂载、Celery 任务与业务分发
├── modules/     业务模块（彼此不 import，只经 contracts 端口协作）
│   ├── identity/    账号、会话、注册审核、工作区与成员
│   ├── models/      模型配置、探测、Chat/Embedding/Rerank/Vision 适配
│   ├── knowledge/   知识库、文档、版本、发布指针
│   ├── ingestion/   上传受理、解析切片、入库流水线、RapidOCR、清理
│   ├── retrieval/   混合检索、RRF、引用定位、索引代次与迁移
│   ├── qa/          证据门控、受控生成、引用校验、SSE 与会话
│   ├── runtime/     运行记录、取消意图、审计查询、崩溃恢复
│   ├── evaluation/  评测占位（固定 501，结构与入口就绪）
│   └── migration/   存量迁移占位（不在本轮范围）
├── contracts/   跨模块 DTO 与 Protocol（唯一来源）
├── shared/      db / security / web / observability
├── worker/      Worker 入口与任务自动发现
└── devtools/    测试支撑（Fake、种子、Mock、REST 客户端），禁止进入生产
```

依赖方向单向：`app → modules → contracts/shared`，由 `uv run lint-imports` 强制。

## 接口与关键状态

- **基础路径** `/api/v1`。管理类接口使用 `{data, request_id}` 包络；业务接口（上传、任务、检索、问答）直接返回 DTO / SSE。
- **错误包络**：`{error: {code, message, retryable, details}, request_id}`。
- **上传**：新内容 `201` + `job_id`；内容未变 `200` + `SKIPPED`；超限 `413`；类型不支持（含 `.doc`）`415`；队列不可用 `503`。
- **任务状态**（`JobStatus`）：`QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED`；阶段含 `PARSE / OCR / OCR_REVIEW / VISION / VISION_REVIEW / CHUNK / EMBED / INDEX / PUBLISH / DONE`。
- **版本状态**（`VersionStatus`）：`QUEUED / PARSING / READY / FAILED`。
- **运行终态**（`RunStatus`）：`RUNNING → COMPLETED / CANCELLED / FAILED / TIMEOUT`。
- **SSE 事件**：`meta → delta… → citations → done | error`；`citations` 只含 `ref / locator / title / rank / quote_hash`，**不含正文**；`done.status` 为 `COMPLETED / CANCELLED / TIMEOUT / FAILED`，`answer_kind` 为 `ANSWER / REFUSAL / PARTIAL / NONE`。
- **问答**：`POST /qa/ask` 的 `stream` 区分 SSE 与同步；同步模式消费同一事件流并同样落库。
- **越权口径**：跨工作区 `403`；同工作区他人文档/不存在 `404`；已删除或已被替换的引用 `410`。

## 快速开始

```powershell
uv sync
docker compose -f docker/docker-compose.test.yml up -d   # PG + Redis
$env:DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
uv run alembic upgrade head
uv run uvicorn pyknora.app.main:app --reload           # 另开一个终端跑 Worker
uv run python -m pyknora.worker --pool=solo
```

局域网演示（HTTP，含模型离线替身）：

```powershell
cd frontend; npm install; npm run build; cd ..
powershell -File scripts/lan-up.ps1      # 起 nginx/api/worker/db/redis，并打印访问地址
powershell -File scripts/lan-smoke.ps1   # 冒烟：注册审核、上传轮询、检索、问答、清理
docker compose -f docker/docker-compose.lan.yml down   # 停止（保留数据卷）
```

访问 `http://<局域网IP>/` 即为前端页面。前端开发详见 [frontend/README.md](frontend/README.md)。

常用命令与测试分层见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)；接口全流程见
[docs/FRONTEND-INTEGRATION.md](docs/FRONTEND-INTEGRATION.md)。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 结构、模块模板、协作方式、测试与命令 |
| [docs/FRONTEND-INTEGRATION.md](docs/FRONTEND-INTEGRATION.md) | 登录 → 上传 → 轮询 → 检索 → 流式问答一页对接说明 |
| [docs/adr/](docs/adr/) | 模块化单体、契约优先、库归属、Celery 队列、两角色权限 |
| [Yao/Bugfix-Walkthrough.md](Yao/Bugfix-Walkthrough.md) | 全流程讲解与功能清单 |
| [src/pyknora/contracts/](src/pyknora/contracts/README.md) | 代码契约：跨模块接口与数据形状的唯一来源 |
| `src/pyknora/modules/*/README.md` | 各模块职责、对外接口与当前状态 |

## 验收口径

七项上线门槛（P95 延迟、入库成功率、引用准确率、拒答准确率、越权拦截率等）见
`Yao/Bugfix-PLAN.md` §4；本轮以真实 PG + Celery 的端到端用例、越权回归与局域网冒烟为准。
