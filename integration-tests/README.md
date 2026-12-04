# integration-tests · 契约回归与场景集成

> **依据：** 代码契约 `src/pyknora/contracts/`（接口与字段的唯一来源，开发中统一）。
> 场景需要外部依赖时先 `docker compose -f docker/docker-compose.test.yml up -d`。

## 1. 组织

- `contract/`：契约回归（SSE 事件顺序、`JobPayloadV1` 载荷）。
- `scenarios/<场景>/`：跨模块端到端场景，一个场景一个目录，自带 `conftest.py`，
  README 写验收编号与运行命令。

## 2. 契约回归

| 测试 | 校验 |
| --- | --- |
| `test_sse_event_order.py` | `meta → delta… → citations → done|error`；终态唯一，citations 不含正文 |
| `test_job_payload.py` | `JobPayloadV1{schema_version:1,...}` 字段、任务类型与幂等键必填 |

## 3. 场景

| 场景 | 重点 | 外部依赖 |
| --- | --- | --- |
| `s01_tenant_isolation` | 单工作区、两角色、跨租户 403、归属过滤、运行/审计隔离 | 无（SQLite + ASGI） |
| `s02_ingest_pipeline` | 上传/幂等/两段事务/重试/巡检/归属与引用 | 真实 PG；部分真实 Celery |
| `s03_queue_chain` | API 只投递、独立 Worker、broker 宕机 503 | 真实 PG + Redis + Worker |
| `s04_qa_trust` | 运行记录、审计、引用脱敏与撤权、RRF 门控、vector 模式 | 真实 PG |
| `s05_cleanup` | 删文档/删库后的分批清理与幂等 | 真实 PG |
| `s06_embedding_migration` | 规划→重建→补跑→校验→激活切配置→回滚 | 真实 PG |
| `s07_recognition` | 扫描 PDF/图片识别、阈值降级、`.doc` 415 | 真实 PG |
| `s08_e2e` | 端到端九步（注册→配模型→建库→上传→轮询→检索→问答） | 真实 PG + Redis + Worker |
| `s09_authz_regression` | 越权回归（端口层 + 真实 HTTP 层） | 无（Fake + ASGI）；另有 PG 用例 |
| `s09_authz_regression` | 越权回归专项 AUTH-01~12（授权判定 + 检索/引用 Fake 层） | **已落地**（11 passed, 1 skip；HTTP 层 M2、AUTH-12 M3） |

## 4. 运行

```powershell
uv run pytest integration-tests          # 全部
uv run pytest integration-tests/scenarios/s01_tenant_isolation
```

新场景约定：复制 s01 的目录形态（`conftest.py` + `test_*.py` + `README.md`），
夹具幂等，失败输出 `request_id` / `run_id` / `job_id`。
