# integration-tests · 契约回归与场景集成

> **依据：** [系统架构](../architecture/overview.md) §11（设计参考）与代码契约
> `src/pyknora/contracts/`（接口与字段的唯一来源，开发中统一）。
> 场景需要外部依赖时先 `docker compose -f docker/docker-compose.test.yml up -d`。

## 1. 组织

- `contract/`：契约回归（SSE 事件顺序、`JobPayloadV1` 载荷）。
- `scenarios/<场景>/`：跨模块端到端场景，一个场景一个目录，自带 `conftest.py`，
  README 写验收编号与运行命令。

## 2. 契约回归

| 测试 | 校验 |
| --- | --- |
| `test_sse_event_order.py` | `run.started` → `answer.delta`* → `answer.citation`* → (`run.error`?) → `run.finished`；终态唯一（qa 模块实现后启用） |
| `test_job_payload.py` | `JobPayloadV1{schema_version:1,...}` 字段与幂等键必填 |

## 3. 场景（架构 §11.1 测试矩阵）

| 场景 | 重点 | 状态 |
| --- | --- | --- |
| `s01_tenant_isolation` | 同人跨租户不同角色；跨租户 403；撤权即时生效；运行/审计隔离 | **已落地**（进程内 SQLite + ASGI） |
| s02 文件入库与发布 | 30MB 边界、五格式、覆盖、重试、级联删除 | 待 knowledge/ingestion |
| s03 OCR 降级与复核 | 初检/降级/复核路径、空白页、旧版保留 | 待 ingestion |
| s04 URL 合规导入 | 白名单、robots、SSRF、去重 | 待 ingestion |
| s05 混合问答与引用 | 检索、拒答、引用定位、冲突并列 | 待 qa |
| s06 取消与限额 | 1 秒停更、后台取消、终态、审计 | 待 qa + runtime |
| s07 模型配置隔离 | 双租户三类探测、维度、凭据隔离 | 待 models 补齐 |
| s08 迁移与评测门禁 | WeKnora 迁移、七项门槛 | 待 migration/evaluation |
| `s09_authz_regression` | 越权回归专项 AUTH-01~12（授权判定 + 检索/引用 Fake 层） | **已落地**（11 passed, 1 skip；HTTP 层 M2、AUTH-12 M3） |

## 4. 运行

```powershell
uv run pytest integration-tests          # 全部
uv run pytest integration-tests/scenarios/s01_tenant_isolation
```

新场景约定：复制 s01 的目录形态（`conftest.py` + `test_*.py` + `README.md`），
夹具幂等，失败输出 `request_id` / `run_id` / `job_id`。
