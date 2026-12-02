# ADR-0004：按模块组织代码，小组共同开发一个模块

## 状态

已接受（2026-12-02，项目组长裁定）

## 背景

此前按「A/B/C/D 四人四域」划分目录与写入边界：每人一个域目录，共享的
`contracts/` 四人共管、`app/` 集中登记路由与装配、`pyproject.toml` 集中放依赖
与工具配置。实际协作中的结果：

- 长命名的个人分支各自积累，合并冲突集中在共管文件
  （`contracts/ports.py` 四人各写一版；`pyproject.toml` 合并丢失过依赖与配置；
  `.gitignore`、文档也冲突过）；
- 「阶段 1 冻结全部契约」没有发生，四人按各自理解定义了同名类型；
- 下一阶段的工作方式改为**四人共同完成一个功能/模块**，人与目录不再绑定。

## 决策

- **目录按系统架构的模块（M1–M8）划分**：`src/pyknora/modules/<模块>/`，
  与人无关；做什么功能由小组商定。
- **模块内按层认领**（契约+API / 业务 / 数据 / 测试），同文件同时间单人持有。
- **消灭中央登记文件**：
  - 路由：模块根 `api.py` 定义 `router`/`routers`，`app/routers.py` 自动挂载；
  - 表：模块内 `models` 文件自动进迁移 metadata（`shared/db/metadata.py`）；
  - Worker 任务：模块内 `tasks` 文件由 Worker 入口自动注册（入口随 ingestion 建立）。
- **契约按模块一个文件**（见 ADR-0002），通用形状（common/enums/errors）追加式。
- **工具配置与依赖清单分离**：`ruff.toml`、`pytest.ini`、`.importlinter` 独立于
  `pyproject.toml`，全部由组长维护。
- **结构护栏**：import-linter 强制「模块互不导入」「app → modules → contracts/shared
  单向」「devtools 不依赖业务模块」，CI 执行同一检查。

## 备选方案

| 方案 | 优点 | 缺点 | 结论 |
| --- | --- | --- | --- |
| 维持按人四域 + 短分支 | 边界清晰 | 与新工作方式（共同开发一个模块）冲突；共管文件继续是雷区 | 否决 |
| 按技术层分层（全局 controllers/services/…） | 文件分散、冲突少 | 改一个功能要跨多个目录，认知成本高 | 否决 |
| 按模块划分 + 自动发现 | 一个功能的代码在一个目录；加东西不改共享文件 | 需要 import-linter 等护栏防止模块互相 import | 采纳 |

## 影响

- 正面：四人同改一个模块时按文件分工，冲突面大幅缩小；A/B/C 旧分支按
  对照表（DEVELOPMENT.md §7）迁移即可。
- 代价：模块间协作必须走契约与端口，联调前需要每模块一次对齐会；
  个人旧分支需要一次性 rebase 适配。
- 同步项：`docs/DEVELOPMENT.md`、`docs/COLLABORATION.md`、`.importlinter`。

## 复核

组长（D）；A/B/C 各自迁移旧分支时复核。
