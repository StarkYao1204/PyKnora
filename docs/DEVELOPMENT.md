# PyKnora 开发说明

代码放在哪、怎么加接口 / 表 / 任务、怎么验证。架构层面的来龙去脉见 [ARCHITECTURE.md](ARCHITECTURE.md)，接口的端到端用法见 [API-WALKTHROUGH.md](API-WALKTHROUGH.md)。

## 1. 目录与分层

```text
src/pyknora/
├── app/         装配层：应用工厂、容器、路由自动挂载、任务分发、Celery 应用
├── modules/     业务模块，彼此不 import
├── contracts/   跨模块的数据形状（DTO / 枚举）与端口（Protocol）
├── shared/      db / security / web / observability / heartbeat，不含业务规则
├── worker/      Worker 入口与任务自动发现
└── devtools/    测试支撑，生产环境禁止加载
```

依赖方向单向，由 `uv run lint-imports` 强制：

```text
app（装配层）
  ↓
modules/*（业务模块，彼此互不 import）
  ↓
contracts / shared
```

模块之间协作只有三种方式：

1. 引用 `contracts/<模块>.py` 里的 DTO、枚举或 Protocol；
2. 在本模块声明需要的端口，由 `app/container.py` 在装配时注入实现；
3. 需要多个模块协同完成一件事时（入库流水线、索引迁移、全量重建、授权检索），由 `app/` 下的装配类把各模块的实现装进同一个运行时，模块内部只依赖端口。

`app/` 是唯一允许同时引用多个业务模块实现的地方，跨模块的实现一律通过构造参数注入。

## 2. 自动发现约定

新增以下三类东西不需要修改任何中央登记文件：

| 约定 | 放哪 | 谁发现 |
| --- | --- | --- |
| HTTP 路由 | 模块根 `api.py`，定义 `router`（单个）或 `routers`（列表） | `app/routers.py` 自动挂载到 `/api/v1` |
| 数据表 | 模块内名为 `models` 的文件 | `shared/db/metadata.py` 自动汇总进迁移 metadata |
| 入库类任务处理器 | 模块内 `tasks.py` 的 `TASK_HANDLERS` | `worker/app.py` 自动发现 |

模块内部布局（多数模块遵循）：

```text
modules/<name>/
├── README.md        # 职责、接口、实现要点
├── api.py           # 路由
├── service.py       # 业务逻辑
├── repository.py    # 数据访问
├── models.py        # 本模块数据表
├── adapters/        # 本模块对端口的实现
├── tasks.py         # Worker 任务（有异步任务才建）
└── tests/           # 本模块单测
```

## 3. 权限模型

- 两个角色：`WORKSPACE_ADMIN` / `USER`；一个账号只属于一个工作区（`workspace_members.user_id` 唯一）。
- 每个成员至多一个**个人知识库**（`knowledge_bases` 上 `(workspace_id, owner_user_id)` 的部分唯一索引）。建库、改库、删库仅管理员；普通用户首次使用时通过 `POST .../knowledge-bases/personal` 自动获得自己的库。
- 普通用户只能看到、检索、引用自己上传的文档；同工作区内他人的库与文档一律 404。
- 跨工作区资源 403；已删除或被替换的引用 410；被停用或未激活的账号 403。
- 角色随请求从成员表重新解析，不信任请求体或会话里的角色字段。
- 库级授权表 `kb_access` 与建库标记 `can_create_kb` 已删除，不要再引用。

## 4. 配置

配置由 `pydantic-settings` 从环境变量与 `.env` 读取（环境变量优先），模型在
`src/pyknora/settings.py`，带注释的完整样例见仓库根目录的 `.env.example`。

- `Settings` 是唯一的配置来源；模块里不要直接读 `os.environ`。
- `APP_ENV=production` 时启动前强制核验：`MASTER_KEY` 非空、会话 Cookie 名以 `__Host-` 开头且 `Secure`。
- 模型既可由环境变量提供（`CHAT_*` / `EMBEDDING_*` / `RERANK_*` / `VISION_*`），也可由管理员在库里配置版本；库里的生效配置优先，未配置时回落环境变量。
- 模型 API Key 用 `MASTER_KEY` 派生的密钥做 AES-GCM 信封加密后落库，更换主密钥会使已存的配置无法解密。

## 5. 常见开发动作

**加接口**：在模块 `api.py` 加路由 → `service.py` 加方法 → `tests/` 加用例。

- 变更类请求（POST / PUT / PATCH / DELETE）必须挂 `Depends(require_csrf)`；只读的 POST 查询除外。
- 管理员接口用 `Depends(require_admin)`，需要登录的接口用 `Depends(current_context)`。
- 业务错误抛 `DomainError(code, message)`，由 `app/error_handlers.py` 统一转成错误包络；未预期异常同样返回统一包络（`INTERNAL_ERROR` + `request_id`），堆栈只进日志。
- 错误码与 HTTP 状态的映射在 `contracts/errors.py`；`details` 字段按白名单裁剪，新增可公开的字段要登记到 `ERROR_DETAILS_WHITELIST`。

**加表 / 改表**：在模块 `models.py` 定义 → 新增迁移 → 空库跑一遍 `alembic upgrade head`。

- 迁移文件在 `migrations/versions/`，revision 号是四位数字，接在当前最大号之后（当前到 `0405`）；`scripts/migrate.ps1` 会检查是否单头。
- 给已有数据的表加非空列时，按「加可空列 → 回填 → 再置非空」三步写（见 `0403`）。
- `migrations/env.py` 通过 `import_module_tables()` 汇总所有模块的表定义。

**加任务类型**：

1. `contracts/enums.py` 的 `JobType` 追加枚举值；
2. `contracts/knowledge.py` 的 `JobPayloadV1.check_job_type_fields` 声明该类型必填的归属字段；
3. `app/jobs.py` 的 `_EXECUTORS` 追加分发；
4. 载荷里没有 `document_id` / `version_id` 的类型（清理、迁移、重建）要加进
   `modules/ingestion/postgres.py` 里 `PostgresJobControl.claim` 的免门禁分支，否则领取 SQL 会因为校验文档存活而永远领不到；
5. 处理逻辑放到对应运行时；入库类处理器放在模块 `tasks.py` 并登记 `TASK_HANDLERS`。

所有任务类型都经过 `app/jobs.py` 的 `execute_job_with_timeout`：超过 `JOB_TIME_LIMIT_SECONDS` 即取消流水线并登记为超时失败。任务状态与重试机制见 [ARCHITECTURE.md](ARCHITECTURE.md#异步任务)。

**调用模型**：一律经 `contracts/models.py` 的端口。`ModelConfigPort.get_runtime` 返回短生命周期的运行凭据，不要在模块里直接读表取密钥。上游返回 429 / 5xx 时抛 `retryable=True` 的 `DomainError`，任务才会自动重试。

## 6. 测试分层

| 类别 | 位置 | 外部依赖 | 运行 |
| --- | --- | --- | --- |
| 单元测试 | `src/pyknora/**/tests/` | 无（内存 SQLite / Fake） | `uv run pytest src/pyknora` |
| DTO 与事件顺序回归 | `integration-tests/contract/` | 无 | `uv run pytest integration-tests/contract` |
| 轻量场景（真实路由 + SQLite） | `integration-tests/scenarios/s01_*`、`s09_*` | 无 | 随默认 `pytest` 一起跑 |
| 真实 PostgreSQL 场景 | `s02`、`s04`–`s07`、`s10` | PostgreSQL + Redis（容器） | 设 `PYKNORA_PG_INTEGRATION=1` |
| 真实队列链路 | `s03`、`s08` | 另需 Redis 与 Celery Worker | 再设 `PYKNORA_CELERY_INTEGRATION=1` |

```powershell
# 不依赖外部服务（与 CI 相同）
uv run pytest -q

# 真实 PostgreSQL
docker compose -f docker/docker-compose.test.yml up -d
$env:PYKNORA_PG_INTEGRATION="1"
$env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
uv run alembic upgrade head          # DATABASE_URL 指向同一个测试库
uv run pytest integration-tests -q

# 真实 PostgreSQL + Celery
$env:PYKNORA_CELERY_INTEGRATION="1"
$env:PYKNORA_TEST_REDIS_URL="redis://localhost:6379/1"
uv run pytest integration-tests -q
```

真实数据库场景按工作区自建自清数据，可以在同一个测试库上反复运行。各场景覆盖的内容见
[integration-tests/README.md](../integration-tests/README.md)。

## 7. 命令速查

```powershell
uv sync                                  # 安装依赖
uv run pytest -q                         # 全部测试（不含需要外部服务的场景）
uv run ruff format .                     # 格式化
uv run ruff check .                      # lint
uv run lint-imports                      # 结构护栏
uv run alembic upgrade head              # 迁移到 DATABASE_URL 指向的库
uv run alembic heads                     # 查看迁移头（应为单头）
make lint / make format / make test      # 等价入口
```

Windows 脚本（`scripts/`）：

| 脚本 | 用途 |
| --- | --- |
| `bootstrap.ps1` | 首次初始化：从 `.env.example` 生成 `.env`、安装依赖、执行迁移 |
| `dev-api.ps1` | 启动 API（`127.0.0.1:8000`，热重载） |
| `dev-worker.ps1` | 启动 Worker；`-Concurrency N` 设并发，`-NoBeat` 关闭内置巡检 |
| `test.ps1` / `test.ps1 -Module identity` | 全部测试 / 单个模块的测试 |
| `lint.ps1` / `migrate.ps1` / `seed.ps1` | 格式与 lint / 迁移并检查单头 / 载入种子数据 |
| `lan-up.ps1` / `lan-firewall.ps1` / `lan-smoke.ps1` | 局域网演示：启动 / 放行端口 / 冒烟 |

## 8. 注意事项

- 三份 compose 文件不要两两同时启动：HTTPS 形态与测试依赖都会发布 5432，HTTPS 形态与局域网形态都会发布 80。
- 开发库 `pyknora` 与测试库 `pyknora_test` 是分开的；集成测试默认使用后者（可用 `PYKNORA_TEST_DATABASE_URL` 覆盖）。
- `.env` 与 `.env.lan` 属于本地私有配置，已被 `.gitignore` 忽略，不要读取、打印或提交其中的值。
- API 按单进程设计：问答的取消信号只在进程内传递，多实例部署需要另行设计跨进程的取消广播。
- 删除是软删加异步清理：删除事务里只登记清理任务，不在事务内同步大范围删索引或切片。
- 索引代次退役后，它的向量与切片正文仍保留（旧引用要能读到原文），目前没有自动回收。
- Worker 在 Windows 宿主机上使用 solo 进程池，该池不实现 Celery 的信号超时；任务时限由进程内的协作式超时保证，任何进程池下都生效。
