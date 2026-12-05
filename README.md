# PyKnora

可信 RAG（检索增强问答）系统：上传文档 → 后台解析入库 → 混合检索 → 只依据授权证据生成回答，每个结论都带可核验的引用。

一个账号只属于一个工作区；工作区内分两种角色：**管理员**维护成员、知识库与模型配置，**普通用户**只看得到自己上传的文档。每个成员有自己的个人知识库，彼此隔离。

## 已实现功能

**账号与权限**

- 自助注册 → 管理员审核 → 登录；管理员也可直接建号，或凭部署验证码新建工作区并成为管理员。
- 两角色：`WORKSPACE_ADMIN` / `USER`。普通用户的检索、引用、问答都只覆盖自己上传的文档，他人的资源一律按不存在（404）处理。
- 服务端会话（数据库只存令牌摘要）、CSRF 双提交校验、按来源地址 + 账号的登录限流、成员停用即时生效、改密 / 重置口令后旧会话失效。

**知识库与文档**

- 管理员替成员创建个人知识库、改名、删除；普通用户首次使用时自动获得自己的库。
- 文档多版本：按内容哈希去重，旧版本晚到不会覆盖新版本；删除为软删，检索与引用立即失效，存储由后台任务回收。

**入库流水线**（异步，Celery Worker 执行）

- 格式：TXT / MD / PDF / DOCX / HTML，以及 PNG / JPG / BMP / TIFF / WebP 图片；`.doc` 明确拒绝（415）。
- PDF 逐页提取文字层；文字不足的页依次尝试本地 RapidOCR、多模态模型；无法提取的页会在任务详情里提示。
- 切片按行数与字符预算双重限制；向量（pgvector）与关键词（全文索引）双路写入。
- 任务有阶段进度、心跳、自动退避重试、卡死巡检与执行时限，可在页面上查看失败原因并手动重试。

**检索**

- 向量 + 关键词双路召回，RRF 融合，可选 Rerank 精排（失败自动降级为纯 RRF）。
- 工作区级参数：Top K、候选池、RRF k、两路权重、阈值、精排开关、默认模式、查询改写，保存即生效。

**问答**

- 证据门控：没有证据时固定拒答，不调用模型。
- 流式回答（SSE）与同步回答共用同一条事件流；回答中的 `[n]` 引用逐条回读原文做二次鉴权，只保存定位与哈希，不保存正文。
- 会话历史保存在服务端；支持中途取消、输出时长与长度预算；引用可打开原文并校验内容未变。

**索引运维**（管理员）

- 索引代次：构建候选代次 → 四项校验 → 原子激活 / 回滚。
- 更换 Embedding 模型：按知识库发起迁移，重建向量后校验并激活，配置随代次同事务切换。
- 切片参数变更：全量重建（重新解析、切片、嵌入），完成后自动切换。

**模型配置**

- Chat / Embedding / Rerank / Vision 四类配置，支持多版本、连通性探测与启用；也可由环境变量提供。
- 任何 OpenAI 兼容接口均可接入；未配置外部模型时可使用内置离线替身，整条链路不联网也能跑通。

**运行与审计**

- 每次问答都有运行记录（状态、失败原因）；登录、越权、增删改、模型与代次变更写入审计事件，可按动作、运行号、时间区间查询。

评测接口为占位（固定返回 501），数据结构与入口已就绪。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.13 + FastAPI + Pydantic + Uvicorn（REST / SSE） |
| 数据 | PostgreSQL 17 + pgvector；SQLAlchemy 2.0 async + Alembic；Jieba 分词 + `tsvector` / GIN |
| 异步任务 | Celery + Redis（只做消息通道；任务状态全部在 PostgreSQL；Worker 内置 beat 巡检） |
| 解析 | PDFium（`pypdfium2`）、`python-docx`、Trafilatura；本地 RapidOCR + Pillow；多模态走 OpenAI 兼容模型 |
| 模型 | OpenAI 兼容的 Chat / Embedding / Rerank / Vision，经 LangChain 与 httpx 调用 |
| 安全 | 服务端会话 + HttpOnly Cookie、CSRF 双提交、AES-GCM 信封加密、argon2id 口令哈希 |
| 前端 | Vue 3 + TypeScript + Vite（`frontend/`），经 REST / SSE 接入，构建产物由 nginx 托管 |

## 代码结构

```text
src/pyknora/
├── app/         装配层：应用工厂、容器、路由自动挂载、任务分发与 Celery 应用
├── modules/     业务模块（彼此不 import，只经 contracts 的类型与端口协作）
│   ├── identity/    账号、会话、注册审核、工作区与成员、权限判定
│   ├── models/      模型配置、探测，Chat / Embedding / Rerank / Vision 适配
│   ├── knowledge/   知识库、文档、版本、发布指针、原文读取
│   ├── ingestion/   上传受理、解析、切片、入库流水线、RapidOCR、删除清理、任务巡检
│   ├── retrieval/   混合检索、RRF、索引代次、Embedding 迁移与全量重建
│   ├── qa/          证据门控、受控生成、引用校验、SSE、会话
│   ├── runtime/     运行记录、取消意图、审计查询
│   ├── evaluation/  评测占位
│   └── migration/   存量数据迁移占位（未实现）
├── contracts/   跨模块的数据形状与端口定义
├── shared/      db / security / web / observability / heartbeat
├── worker/      Worker 入口与任务自动发现
└── devtools/    测试支撑（Fake、种子、Mock、REST 客户端），生产环境禁止加载

docker/          镜像、compose（HTTPS 形态 / 局域网形态 / 测试依赖）与 nginx 配置
migrations/      Alembic 迁移
integration-tests/  跨模块与真实数据库的集成测试
scripts/         Windows 下的启动、迁移、冒烟与局域网脚本
mocks/           外部服务 HTTP 替身
test-fixtures/   共享测试数据
frontend/        前端工程
docs/            开发说明、架构、接口全流程
```

依赖方向单向：`app → modules → contracts / shared`，由 `uv run lint-imports` 强制。

## 快速开始

### 本地开发

```powershell
uv sync                                                    # 安装依赖
docker compose -f docker/docker-compose.test.yml up -d     # PostgreSQL + Redis
Copy-Item .env.example .env                                # 按需修改（首次）
uv run alembic upgrade head                                # 迁移到 DATABASE_URL 指向的库
uv run pyknora ops create-user --username admin --password "<15–64 位口令>"
uv run pyknora ops create-workspace --name "我的工作区" --admin-username admin

uv run uvicorn pyknora.app.main:app --reload               # API：http://127.0.0.1:8000
uv run pyknora worker                                      # Worker：另开一个终端
cd frontend; npm install; npm run dev                     # 前端：另开一个终端
```

- 入库前工作区必须有可用的 Embedding 配置：在 `.env` 里配置（离线可用 `EMBEDDING_PROVIDER=mock`、`EMBEDDING_MODEL=mock-embedding`），或登录后由管理员在「模型配置」页添加并探测。未配置时上传会被拒绝并给出提示。
- 已有账号也可在页面自助注册（待审核），或凭 `ADMIN_REGISTER_CODE` 新建工作区并直接成为管理员。
- 接口文档：`http://127.0.0.1:8000/docs`（Swagger，写操作会自动携带 CSRF 令牌）。

### 局域网演示（HTTP）

```powershell
cd frontend; npm install; npm run build; cd ..
powershell -ExecutionPolicy Bypass -File scripts/lan-up.ps1        # 起 nginx / api / worker / redis / db
powershell -ExecutionPolicy Bypass -File scripts/lan-firewall.ps1  # 放行入站端口（需管理员，只需一次）
powershell -ExecutionPolicy Bypass -File scripts/lan-smoke.ps1     # 冒烟：建号、上传、检索、归属隔离、问答
docker compose -f docker/docker-compose.lan.yml down               # 停止（加 -v 同时删除数据卷）
```

`lan-up.ps1` 首次运行会从 `.env.lan.example` 生成 `.env.lan`，默认使用离线模型替身，并生成随机主密钥与建管理员验证码（打印在终端）。启动后访问 `http://<局域网IP>/` 即为前端页面。

### HTTPS 形态

```powershell
# 准备 certs/fullchain.pem 与 certs/privkey.pem，并在 .env 中填写 MASTER_KEY 等生产配置
uv run alembic upgrade head                                 # 先迁移（数据库默认发布在 127.0.0.1:5432）
docker compose -f docker/docker-compose.yml up -d --build   # nginx(TLS) / api / worker / redis / db
```

前端需先 `cd frontend; npm run build`，产物由 nginx 托管。数据库端口默认只绑定本机；需要从其它机器直连时用 `DB_PORT=5432` 启动。

## 配置

全部配置项及说明见 [`.env.example`](.env.example)（局域网形态见 [`.env.lan.example`](.env.lan.example)）。常用项：

| 变量 | 说明 |
| --- | --- |
| `APP_ENV` | `production` 时启动前强制核验主密钥、Cookie 等安全配置 |
| `DATABASE_URL` / `REDIS_URL` | 数据库与 broker 地址 |
| `INGEST_QUEUE` | `celery`（API 只投递、Worker 执行）或 `inline`（投递即在进程内执行，仅用于开发与测试） |
| `MASTER_KEY` | 加密落库的模型 API Key；生产必填 |
| `ADMIN_REGISTER_CODE` | 建管理员验证码；留空则关闭该接口 |
| `MAX_UPLOAD_BYTES` | 单文件上限，默认 30 MB |
| `CHAT_*` / `EMBEDDING_*` / `RERANK_*` / `VISION_*` | 环境变量方式的模型配置，留空表示未配置 |
| `OCR_BACKEND` | `rapidocr`（默认）/ `mock` / `disabled` |
| `JOB_*` | 任务最大尝试次数、卡死判定时长、巡检间隔、重试退避、执行时限 |

## 测试与检查

```powershell
uv run pytest -q                 # 单测 + 不依赖外部服务的集成用例
uv run ruff format --check .     # 格式
uv run ruff check .              # lint
uv run lint-imports              # 结构护栏
```

真实 PostgreSQL / Celery 的集成场景需要先设置 `PYKNORA_PG_INTEGRATION=1`（及 `PYKNORA_CELERY_INTEGRATION=1`），详见 [integration-tests/README.md](integration-tests/README.md)。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构与设计：分层、任务生命周期、索引代次、权限模型、安全 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 开发说明：目录约定、常见开发动作、测试分层、命令速查 |
| [docs/API-WALKTHROUGH.md](docs/API-WALKTHROUGH.md) | 接口全流程：登录 → 建库 → 上传 → 轮询 → 检索 → 问答 → 引用 |
| [frontend/README.md](frontend/README.md) | 前端工程：本地开发、构建部署、页面与接口 |
| [integration-tests/README.md](integration-tests/README.md) | 集成测试的场景清单与运行方式 |
| [src/pyknora/contracts/README.md](src/pyknora/contracts/README.md) | 跨模块数据形状与端口 |
| [src/pyknora/shared/README.md](src/pyknora/shared/README.md) | 共享基础设施 |
| [src/pyknora/worker/README.md](src/pyknora/worker/README.md) | Worker 入口与任务类型 |
| [src/pyknora/devtools/README.md](src/pyknora/devtools/README.md) | 测试支撑：Fake、种子、Mock、客户端 |
| `src/pyknora/modules/*/README.md` | 各模块的职责、接口与实现要点 |
