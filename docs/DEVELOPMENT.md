# PyKnora 开发说明

> 本说明面向所有成员：代码放在哪、四个人怎么一起开发一个模块、怎么验证。
> 协作流程（分支、PR、冲突处理）见 [COLLABORATION.md](COLLABORATION.md)。

## 1. 目录结构与分层

```text
src/pyknora/
├── app/                    装配层：应用工厂、容器、路由自动挂载；不写业务逻辑
├── modules/                业务模块（本目录 = 系统架构 M1–M8）
├── contracts/              跨模块共享的数据类型与端口，按模块一个文件
├── shared/                 基础设施：db / security / web / observability；无业务规则
└── devtools/               测试支撑：Fake、种子、Mock 服务、REST 测试客户端
```

依赖方向**单向**，由 `uv run lint-imports` 强制：

```text
app（装配层）
  ↓
modules/*（业务模块，彼此互不 import）
  ↓
contracts / shared（契约与基础设施）
```

模块之间要协作，只有三条路：

1. **类型与端口**：从 `contracts/<对方模块>.py` import DTO / 枚举 / Protocol；
2. **端口调用**：自己声明需要什么（Protocol），实现由 `app/container.py` 注入，绝不 import 对方的 service/repository；
3. **HTTP 接口**：走对方的 REST 路由。

## 2. 模块内部布局（推荐模板）

```text
modules/<name>/
├── README.md        # 职责、对应 FR/AC、对外接口、当前进度（一屏以内）
├── api.py           # 模块路由入口：定义 router（单个）或 routers（列表）
├── service.py       # 业务逻辑
├── repository.py    # 数据访问
├── models.py        # 本模块的数据表（ORM）
├── adapters/        # 本模块对外端口的实现
├── tasks.py         # Worker 任务（有异步任务才建）
└── tests/           # 本模块单测
```

这只是**推荐默认**：模块大了可以再分子包（如 `identity/accounts/`、`identity/tenancy/`，
`models/config/`、`models/providers/`），文件名也可以按需增减。唯一要求是
对外的东西放固定位置（见下节），内部组织由模块自己定。

三个自动约定，免登记、免改中央文件：

| 约定 | 放哪 | 谁来发现 |
| --- | --- | --- |
| HTTP 路由 | 模块根的 `api.py`（`router` / `routers`） | `app/routers.py` 自动挂载 |
| 数据表 | 模块内名为 `models` 的文件 | `shared/db/metadata.py` 自动注册进迁移 metadata |
| Worker 任务 | 模块内名为 `tasks` 的文件 | Worker 入口（ingestion 开工时建立）自动注册 |

## 3. 四个人怎么共同开发一个模块

小组商定本期做哪个模块/功能后，先开一次 30–60 分钟的**对齐会**，产出两样东西：

1. `contracts/<模块>.py` 里本期用到的类型与端口（以
   [统一接口契约](contracts/01-统一接口契约.md)与
   [字段规范](contracts/02-统一数据与字段规范.md)为蓝本，缺的现场定）；
2. 表结构草案（模块 README 里写一版，定稿落进 `models.py` + 迁移）。

然后按层认领，各写各的文件，天然不冲突：

| 角色 | 文件 | 职责 |
| --- | --- | --- |
| 接口层 | `api.py`、`contracts/<模块>.py` | 路由、参数校验、响应封装；契约定稿与维护 |
| 业务层 | `service.py`、`adapters/` | 业务编排、状态机、对外端口的实现 |
| 数据层 | `repository.py`、`models.py`、迁移 | 表定义、查询、事务边界 |
| 验证层 | `tests/`、`devtools/`、`integration-tests/` | 单测、Fake、场景集成、证据 |

一个人也可以横跨多层（模块小的时候），但**同一个文件同一时间只有一个人在改**。
并行改同一层的，先在群里说一声分文件。

## 4. 常见开发动作

**加一个接口（模块内）**：在 `api.py` 加路由 → `service.py` 加方法 → `tests/` 加用例。
路由自动生效，不需要改任何装配文件。

**改/加跨模块接口（契约）**：只改生产方模块的 `contracts/<模块>.py`，
在 PR 里 @ 所有调用方确认；调用方在自己的分支上同步适配。字段尽量只增不改名。

**加一张表**：在模块的 `models.py` 里定义（自动进迁移 metadata）→
`uv run alembic revision --autogenerate -m "<模块>_<说明>"` → 把生成的文件号改成
`<序号>_<模块>_<说明>.py`（序号取当前最大值 +1）→ 空库跑一遍
`uv run alembic upgrade head`。出现多个 head 时由组长执行 `alembic merge heads`。

**跨模块调用**：在 `app/container.py` 把对方实现注入本模块（模块代码只认
`contracts` 里的 Protocol）。单测一律用 `devtools/fakes` 或自己模块内的替身。

**加 Worker 任务**：模块 `tasks.py` 里定义（Procrastinate），入口待 ingestion 开工后自动注册。

**测试怎么分**：

| 类别 | 位置 | 运行 |
| --- | --- | --- |
| 单测 | `modules/<m>/tests/`、`shared/`、`devtools/` | `uv run pytest src/pyknora/modules/<m>` |
| 跨模块场景 | `integration-tests/scenarios/<场景>/` | `uv run pytest integration-tests` |
| 契约回归 | `integration-tests/contract/` | 同上 |

## 5. 命令速查

```powershell
uv run pytest -q                        # 全部测试
uv run pytest src/pyknora/modules/identity -q   # 单个模块
uv run ruff format .                    # 格式化（提交前跑）
uv run ruff check --fix .               # lint + 导入排序自动修复
uv run lint-imports                     # 结构护栏（模块互不导入、分层方向）
uv run alembic upgrade head             # 迁移
make lint / make format / make test     # 等价入口
```

CI（`.github/workflows/ci.yml`）对每个 PR 执行同一套检查；提交前本地跑一遍
`make format && make lint && make test` 即可避免来回。

## 6. devtools 与契约镜像

`devtools/compat/` 里有按《01》《02》整理的契约镜像和 7 个端口的确定性 Fake。
在小组把某模块的契约**统一**之前，devtools 默认使用镜像（不受主干上
尚不一致的真实契约影响）；统一完成后把该模块加进
`devtools/compat/loader.py` 的 `ADOPTED_REAL_MODULES`，删掉对应镜像。
详见 [COLLABORATION.md](COLLABORATION.md) §4。

## 7. 旧路径 → 新路径对照（给迁移分支用）

| 旧（个人分支） | 新（主干） |
| --- | --- |
| `platform/identity/` | `modules/identity/accounts/` |
| `platform/tenancy/` | `modules/identity/tenancy/` |
| `platform/adapters/authz.py` | `modules/identity/adapters/authz.py` |
| `platform/ops.py` | `modules/identity/ops.py`（`evidence` 子命令 → `modules/runtime/evidence.py`） |
| `platform/model_config/` | `modules/models/config/` |
| `platform/adapters/model_config.py` | `modules/models/adapters/model_config.py` |
| `rag/providers/` | `modules/models/providers/` |
| `platform/runtime_control/` | `modules/runtime/` |
| `platform/adapters/run.py` | `modules/runtime/adapters/run.py` |
| `rag/retrieval/` | `modules/retrieval/` |
| `rag/adapters/{index_write,retrieval}.py` | `modules/retrieval/adapters/` |
| `knowledge/catalog/`、`knowledge/documents/` | `modules/knowledge/` |
| `knowledge/ingestion/` | `modules/ingestion/` |
| `knowledge/url_import/` | `modules/ingestion/`（URL 导入属 M4） |
| `knowledge/migration/` | `modules/migration/` |
| `rag/qa/`、`rag/citations/` | `modules/qa/` |
| `quality/vision/`、`quality/review/` | `modules/ingestion/`（识别质量属 M4） |
| `quality/evaluation/` | `modules/evaluation/` |
| `app/dependencies.py` | `shared/web/dependencies.py`（通用依赖）+ 各模块 `api.py` 内的服务 getter |
| `app/request_context.py` | `shared/web/request_context.py` |
| `<域>/router.py`（域路由汇总） | `modules/<m>/api.py`（自动挂载） |
| `contracts/auth.py` | `contracts/identity.py` |
| `contracts/model_config.py` | `contracts/models.py`（并入 ModelConfig 五个 DTO 与 `EmbeddingBatch`） |
| `contracts/qa.py` | `contracts/retrieval.py`（`EmbeddingBatch` 在 `contracts/models.py`） |
| `contracts/ports.py` | 按生产方拆进 `contracts/{identity,models,knowledge,retrieval,runtime,ingestion}.py` |
