# integration-tests · 契约回归与场景集成

> 归属：D 域维护入口与门禁；场景涉及的两域负责人共同复核。
> **依据：** `01-统一接口契约.md`、`02-统一数据与字段规范.md`、`03-系统架构.md` §11。
> 运行前：`docker compose -f docker/docker-compose.test.yml up -d`。

## 1. 组织

- `contract/`：契约回归（OpenAPI、SSE 顺序、`JobPayloadV1`）。
- `scenarios/`：s01–s08 端到端场景。

## 2. 契约回归

| 测试 | 校验 |
| --- | --- |
| `test_openapi_snapshot.py` | 路径、状态码、包络与 `contracts` 一致；未登记变更失败 |
| `test_sse_event_order.py` | `run.started` → `answer.delta`* → `answer.citation`* → (`run.error`?) → `run.finished`；终态唯一 |
| `test_job_payload.py` | `JobPayloadV1{schema_version:1,...}` 字段与幂等键必填 |

## 3. 场景与测试域（架构 §11.1）

| 测试域 | 重点 | 场景 |
| --- | --- | --- |
| 多租户与多角色 | 同人跨租户不同角色、切换重算；跨租户搜索/直读/模型与日志隔离；撤权/删除/覆盖后的历史引用；跨会话取消 | s01、s06 |
| 模型配置独立验收 | 双租户三类探测；Endpoint/凭据隔离；向量维度；Rerank 分数；无效配置拦截 | s07 |
| 文档与 URL | 30MB 边界、五格式、OCR 页码与重试、状态筛选、批量、确认与去重 | s02、s04 |
| OCR 降级与二次审核 | 初检通过/失败降级/低质降级/复核拦截；短页、空白、页码、旧版保留、重试幂等 | s03 |
| 一致性与恢复 | 新版失败保留旧版、发布后旧版失效、重试去重、重复投递、防过期发布、级联删除 | s02 |
| 可信问答 | 节点与分支、跨段落、多轮、引用定位、双拒答、冲突并列 | s05 |
| 流式与限额 | LangGraph→LangChain→SSE 映射、1 秒停更、后台取消、竞态、超限审计 | s06 |
| WeKnora 迁移 | 源版本样本、角色映射、原件与数量、重复迁移、异常清单、迁移后问答 | s08 |

## 4. 七项上线门槛（架构 §1.3）

| 指标 | 基线 |
| --- | --- |
| 非 AI CRUD P95 | < 500 ms（20 并发） |
| 混合检索 P95 | < 1 s（10 万 Chunk） |
| 问答首 Token P95 | < 3 s |
| 支持文件入库成功率 | ≥ 98% |
| 回答引用准确率 | ≥ 95% |
| 无答案拒答准确率 | ≥ 90% |
| 越权安全回归拦截率 | 100% |

另验收 `AC-09.1/09.2`：点击停止后 1 秒内停止新增、保留已输出、`CANCELLED`、后台终止。

## 5. 运行模式

| 模式 | 依赖 | 用途 |
| --- | --- | --- |
| mock | compose 提供 pgvector/nginx/mocks | 日常 CI |
| 真实 | 授权测试端点 | 发布候选验收 |
| 契约 | 无外部依赖 | `ci-contracts.yml` |

## 6. 夹具

- 登录：`GET /auth/csrf` → `POST /auth/login` → 保存 `__Host-pyknora_session` 与 CSRF。
- 建租户/成员/授权；上传文件并轮询 `W/ingestion-jobs/{job_id}` 至 `SUCCEEDED`。
- SSE 客户端：断言事件顺序、`seq` 递增、`run.finished` 终态。
- 所有夹具幂等；失败输出 `request_id`、`run_id`、`job_id`。

## 7. 门禁

- 场景全绿才允许发布候选。
- 契约快照变更必须同步 `contracts`，禁止直接刷新“消错”。
- 失败附请求、响应、追踪 ID。

```powershell
make test-integration
# 等价于：uv run pytest integration-tests
```
