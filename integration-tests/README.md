# integration-tests · 集成测试

跨模块的回归测试：一部分只依赖进程内 SQLite，另一部分需要真实的 PostgreSQL（以及 Redis + Celery Worker）。

## 1. 组织

```text
integration-tests/
├── contract/                    数据形状与事件顺序回归（无外部依赖）
└── scenarios/<场景>/            一个场景一个目录
```

## 2. 数据形状与事件顺序回归

| 测试 | 校验 |
| --- | --- |
| `test_job_payload.py` | `JobPayloadV1` 的往返序列化、必填归属字段、拒绝未知字段；核心枚举取值 |
| `test_sse_event_order.py` | `meta → delta… → citations → done|error` 的顺序；终态唯一；`citations` 不含正文 |

## 3. 场景

| 场景 | 覆盖内容 | 外部依赖 |
| --- | --- | --- |
| `s01_tenant_isolation` | 单工作区、两角色；非成员 / 跨工作区 / 伪造上下文被拒；成员停用即时生效；最后一位管理员的保护；运行与审计的隔离 | 无 |
| `s02_ingest_pipeline` | 上传受理、幂等命中、原文引用；两段事务下阶段可见；瞬时错误的退避重试与预算耗尽、确定性失败、手动重试；过期尝试不能发布；旧版本晚到不覆盖新版本；巡检重排与补投；HTTP 层的上传 → 检索 → 问答，以及成员文档归属隔离 | PostgreSQL |
| `s03_queue_chain` | API 只投递、独立 Worker 进程执行；并发上传立即受理；broker 宕机返回 503；模型网关瞬时失败由 Worker 退避重试后成功 | PostgreSQL + Redis + Worker |
| `s04_qa_trust` | 问答的运行记录与审计、引用不含正文、撤权后立即失效；RRF 阈值拒答与纯向量模式的诊断信息 | PostgreSQL |
| `s05_cleanup` | 删除文档 / 删除知识库后索引条目、切片正文、原件被分批回收，重复执行幂等 | PostgreSQL |
| `s06_embedding_migration` | 换 Embedding 配置：发起迁移 → 期间新上传导致校验不通过 → 补跑 → 校验并激活（配置同事务切换）→ 回滚 | PostgreSQL |
| `s07_recognition` | 扫描 PDF 与图片经识别后可检索；OCR 结果不足时降级到多模态；未配置识别时给出明确提示；`.doc` 返回 415 | PostgreSQL |
| `s08_e2e` | 真实 Worker 上的端到端流程：注册 → 配模型 → 建库 → 上传 → 轮询 → 检索 → 问答 | PostgreSQL + Redis + Worker |
| `s09_authz_regression` | 越权回归（AUTH-01～12）：未登录、跨工作区、他人资源、停用成员、删除后的引用、回滚不恢复已删数据等，覆盖权限判定层与真实 HTTP 路由层；Chat 模型仅管理员可切换；上传新版本与历史去重；投递失败时版本置为失败 | 无 |
| `s10_index_rebuild` | 切片参数变化后的全量重建：重切片、自动激活、Embedding 配置切换、重建后的新上传落在新代次；孤儿计划被关闭；重建任务不走通用重试入口；任务超时兜底 | PostgreSQL |

需要 PostgreSQL 的场景在进程内启动一个 OpenAI 兼容的 Embedding 替身（`pyknora.devtools.mocks.embeddings`），不访问外部网络；`s03` 另有一个会返回 503 的网关替身。

## 4. 运行

```powershell
# 无外部依赖的部分（随 uv run pytest -q 一起执行）
uv run pytest integration-tests/contract integration-tests/scenarios/s01_tenant_isolation integration-tests/scenarios/s09_authz_regression -q

# 真实 PostgreSQL
docker compose -f docker/docker-compose.test.yml up -d
$env:PYKNORA_PG_INTEGRATION="1"
$env:PYKNORA_TEST_DATABASE_URL="postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test"
uv run alembic upgrade head                 # DATABASE_URL 指向同一个测试库
uv run pytest integration-tests -q

# 再加真实 Celery Worker（s03、s08）
$env:PYKNORA_CELERY_INTEGRATION="1"
$env:PYKNORA_TEST_REDIS_URL="redis://localhost:6379/1"
uv run pytest integration-tests -q
```

| 环境变量 | 作用 | 默认值 |
| --- | --- | --- |
| `PYKNORA_PG_INTEGRATION` | 设为 `1` 才运行需要 PostgreSQL 的用例，否则跳过 | 未设置 |
| `PYKNORA_CELERY_INTEGRATION` | 设为 `1` 才运行需要真实队列与 Worker 的用例 | 未设置 |
| `PYKNORA_TEST_DATABASE_URL` | 测试库连接 | `.../pyknora_test` |
| `PYKNORA_TEST_REDIS_URL` | 测试用 broker，与开发用的 0 号库分开 | `redis://localhost:6379/1` |

未设置门控变量时用例显示为跳过，不会失败。

## 5. 约定

- 每个场景用随机工作区 / 账号隔离数据，结束后清理自己造的数据，可以在同一个测试库上反复运行。
- 任务行是全局巡检的对象：测试里造的任务必须带合法载荷，且用例结束后删除。
- 失败信息里带上 `request_id` / `run_id` / `job_id`，便于对照服务端日志。
