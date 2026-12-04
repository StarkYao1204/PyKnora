# PyKnora 开发说明

> 面向参与开发的同学：代码放哪、怎么加接口/表/任务、怎么验证。
> 架构取舍的背景见 [adr/](adr/)；接口全流程见 [FRONTEND-INTEGRATION.md](FRONTEND-INTEGRATION.md)。

## 1. 目录与分层

```text
src/pyknora/
├── app/         装配层：应用工厂、容器、路由自动挂载、Celery 任务与业务分发
├── modules/     业务模块（M1–M8），彼此不 import
├── contracts/   跨模块 DTO 与 Protocol（唯一来源）
├── shared/      db / security / web / observability（无业务规则）
├── worker/      Worker 入口与任务自动发现
└── devtools/    测试支撑（Fake、种子、Mock、REST 客户端），禁止进入生产
```

依赖方向单向，由 `uv run --frozen lint-imports` 强制：

```text
app（装配层）
  ↓
modules/*（业务模块，彼此互不 import）
  ↓
contracts / shared（契约与基础设施）
```

跨模块协作只有三条路：

1. 从 `contracts/<对方模块>.py` import DTO / 枚举 / Protocol；
2. 声明自己需要的 Protocol，实现由 `app/container.py` 装配注入；
3. 走对方的 REST 路由。

## 2. 模块内部布局（推荐模板）

```text
modules/<name>/
├── README.md        # 职责、对外接口、当前状态（一屏以内）
├── api.py           # 路由：定义 router 或 routers
├── service.py       # 业务逻辑
├── repository.py    # 数据访问
├── models.py        # 本模块数据表（自动进迁移 metadata）
├── adapters/        # 本模块对端口的实现
├── tasks.py         # Worker 任务（有异步任务才建）
└── tests/           # 本模块单测
```

三个自动约定（免登记、免改中央文件）：

| 约定 | 放哪 | 谁发现 |
| --- | --- | --- |
| HTTP 路由 | 模块根 `api.py`（`router` / `routers`） | `app/routers.py` 自动挂载 |
| 数据表 | 模块内名为 `models` 的文件 | `shared/db/metadata.py` 自动注册 |
| Worker 任务 | 模块内 `tasks.py` 的 `TASK_HANDLERS` | `worker/app.py` 自动发现 |

## 3. 权限模型（当前口径）

- 两角色：`WORKSPACE_ADMIN` / `USER`；一个账号只属一个工作区。
- 管理员：工作区内 `MANAGE`，可建/改/删库、管理成员、运维代次与迁移。
- 普通用户：`READ/WRITE`，可上传与检索，但**只能看到自己上传的文档**；
  同工作区他人文档统一按 404 处理。
- 跨工作区资源 403；同工作区缺失/无权 404；失效引用 410。
- 库级授权表已下线；不要在新代码里引用 `kb_access` 或 `grant_creator`。

## 4. 常见开发动作

**加接口**：`api.py` 加路由 → `service.py` 加方法 → `tests/` 加用例；路由自动生效。
变更接口强制 CSRF（`Depends(require_csrf)`），管理员接口用 `require_admin`。

**改契约**：只改生产方模块的 `contracts/<模块>.py`，PR 里 @ 调用方；
字段尽量只增可选，改名/改语义需共同评审。

**加表**：在模块 `models.py` 定义 → `uv run alembic revision --autogenerate -m "<说明>"` →
把 revision 号改成连续编号（当前到 `0329`）→ 空库跑一遍 `alembic upgrade head`。
出现多 head 由组长 `alembic merge heads`。

**加 Worker 任务**：
1. `contracts/enums.py` 的 `JobType` 追加类型；
2. `contracts/knowledge.py` 的 `JobPayloadV1` 校验该类型需要的字段；
3. `app/jobs.py` 的 `_EXECUTORS` 追加分发（入库/清理走 ingestion，迁移走 migration）；
4. 处理逻辑放模块 `tasks.py` 并注册 `TASK_HANDLERS`；需要重试/巡检就复用 `ingest_jobs` / `job_attempts`。

**模型调用**：一律经 `contracts/models.py` 的端口；`ModelConfigPort.get_runtime`
返回短生命周期凭据，不要在模块里直连数据库读密钥。

## 5. 测试分层

| 类别 | 位置 | 运行 |
| --- | --- | --- |
| 单测 | `modules/<m>/tests/`、`shared/`、`contracts/`、`devtools/` | `uv run --frozen pytest src` |
| 契约回归 | `integration-tests/contract/` | `uv run --frozen pytest integration-tests/contract` |
| 跨模块场景 | `integration-tests/scenarios/sXX_*/` | `uv run --frozen pytest integration-tests` |
| 真实 PG | 场景内按 `PYKNORA_PG_INTEGRATION=1` 门控 | 需先起测试容器并迁移 `pyknora_test` |
| 真实 PG + Celery | 同上再加 `PYKNORA_CELERY_INTEGRATION=1` | 需 Redis；Worker 子进程由用例启动 |

```powershell
# 无外部依赖
$env:PYTHONUTF8="1"; uv run --frozen pytest src integration-tests -q

# 真实 PG + Celery
$env:PYKNORA_PG_INTEGRATION="1"; $env:PYKNORA_CELERY_INTEGRATION="1"
$env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
$env:PYKNORA_TEST_REDIS_URL="redis://localhost:6379/1"
uv run --frozen pytest integration-tests -q
```

## 6. 命令速查

```powershell
uv sync                                  # 安装依赖
uv run --frozen pytest -q                # 全部测试
uv run --frozen ruff format .            # 格式化
uv run --frozen ruff check .             # lint
uv run --frozen lint-imports             # 结构护栏
uv run alembic upgrade head              # 迁移（DATABASE_URL 指向目标库）
make lint / make format / make test      # 等价入口
```

局域网演示：`scripts/lan-up.ps1` / `lan-smoke.ps1`；停止用
`docker compose -f docker/docker-compose.lan.yml down`（保留数据卷）。
日常开发：`scripts/dev-api.ps1`、`scripts/dev-worker.ps1`。

## 7. 注意事项

- 所有测试与检查一律 `uv run --frozen`（依赖锁已冻结）。
- 开发库 `pyknora` 与测试库 `pyknora_test` 分离；迁移开发库需主人批准。
- `.env` 属本地私有配置，不要读取、打印或提交。
- API 固定单进程（取消信号在进程内）；多实例部署需重新设计取消广播。
- 删除是软删 + 异步清理；不要在删除事务里同步大范围删索引/切片。
