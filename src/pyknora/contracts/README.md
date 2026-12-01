# contracts · 跨域契约（冻结区）

> 契约版本：**p0.1**（D01–D03 冻结）
> 归属：四人共管；任何变更需「生产方 + 全部直接调用方」评审。
> 兼容窗口：同一主版本内只做向后兼容的新增；破坏性变更提升主版本并保留一版兼容层。
> 依据：`docs/architecture/overview.md` §5、§7.2、§8、§10.1。

## 1. 职责

`contracts/` 是四域之间**唯一**的共享面：DTO、枚举、错误、SSE 事件、跨域端口。它不含任何业务实现，也不 import 任何域。

允许依赖：`pydantic`、标准库（`enum` / `typing` / `uuid` / `datetime`）。
禁止依赖：FastAPI、SQLAlchemy、LangChain、任何 `pyknora.*` 业务包。

## 2. 文件清单

| 文件 | 内容 | 主要使用方 |
| --- | --- | --- |
| `version.py` | 契约版本常量、兼容窗口 | 全部 |
| `enums.py` | 角色、文档状态、运行终态、审核结论、引用状态 | 全部 |
| `errors.py` | 错误码、`ApiError`、`FailureView`、`DomainError` 基类 | 全部 |
| `common.py` | `ApiResponse`、`Page`、`Ack`、健康视图 | api / worker |
| `auth.py` | 登录、成员、库授权、`AuthContext`、`AuthorizedScope` | A / B / C |
| `model_config.py` | 模型配置、探测结果、`ModelRuntime`、迁移计划 | A / C |
| `runtime.py` | 执行预算、运行终态、取消信号、审计事件 | A / B / C |
| `knowledge.py` | 知识库、文档版本、任务、URL、`SourceRef` / `Locator` | B / C / D |
| `qa.py` | 会话、消息、检索证据、引用 | C |
| `sse.py` | `run.started` / `delta` / `citation` / `error` / `finished` 五类事件 | C / A |
| `quality.py` | 页输入、识别候选、审核决策、评测报告 | B / D |
| `ports.py` | 12 个跨域 `Protocol` 端口 | 全部 |

## 3. 统一枚举（`enums.py`）

| 枚举 | 取值 | 说明 |
| --- | --- | --- |
| `Role` | `workspace_admin` / `content_contributor` / `knowledge_user` | 每租户一种固定角色 |
| `DocumentStatus` | `queued` / `parsing` / `completed` / `failed` | **用户可见**四态；内部阶段（ocr/vision/indexing）不对外 |
| `RunStatus` | `running` / `completed` / `cancelled` / `failed` / `timeout` | 终态唯一，条件更新落库 |
| `ReviewAction` | `pass` / `fallback` / `skip_blank` / `reject` | 初检与复核共用 |
| `CitationState` | `available` / `forbidden` / `gone` | 预览时二次鉴权结果 |

## 4. 跨域端口清单（12 个）

| # | 端口 | 实现方 | 调用方 | 关键方法 / 用途 |
| --- | --- | --- | --- | --- |
| 1 | `AuthzPort` | A · `platform/adapters/authz.py` | B、C | `authorize(ctx, resource) -> AuthorizedScope` |
| 2 | `ModelConfigPort` | A · `platform/adapters/model_config.py` | B、C | `runtime(workspace_id, model_type) -> ModelRuntime` |
| 3 | `RunPort` | A · `platform/adapters/run.py` | C（B 可选） | 创建 / 推进 / 终结运行，登记审计 |
| 4 | `ContentReader` | B · `knowledge/adapters/content_reader.py` | C | `read_published(scope, doc_ids)` |
| 5 | `ContentMaintenance` | B · `knowledge/adapters/content_maintenance.py` | A | 覆盖 / 删除后的内容侧维护 |
| 6 | `IngestTaskPort` | B · `knowledge/adapters/ingest_task.py` | B、A | `enqueue(JobPayloadV1)`（同事务入队） |
| 7 | `PageQualityPort` | D · `quality/review/adapters.py` | B | `decide(page, policy) -> ReviewDecision` |
| 8 | `VisionPort` | D · `quality/vision/adapter.py` | B | `transcribe(page, budget) -> VisionResult` |
| 9 | `ChatScopePort` | C · `rag/adapters/chat_scope.py` | A | `resolve(session_id, user) -> ChatScope` |
| 10 | `ModelProviderPort` | C · `rag/providers/*` | A | `stream_chat` / `embed_texts` / `rerank` / `probe` |
| 11 | `RetrievalPort` | C · `rag/retrieval/service.py` | C、D | `hybrid_search(scope, query, top_k, budget)` |
| 12 | `IndexWritePort` | C · `rag/retrieval/index_writer.py` | B | `write` / `delete`（双索引） |

**约定：**

- 端口方法只接受 `contracts/*.py` 的 DTO 与标量，不接受 ORM 对象、连接或框架对象。
- 所有方法显式声明预算/超时参数（`RunContext`），实现方必须尊重取消信号。
- 端口签名变更 = 契约变更，必须同步 `devtools/fakes` 与 `integration-tests/contract`。

## 5. 运行终态与预算

- `RunStatus` 五态，终态四个：`completed` / `cancelled` / `failed` / `timeout`。
- 终态通过条件更新落库，完成、取消、超时抢占时只有一次终结生效。
- 预算字段：输入长度、历史范围、证据 Token、图步数、节点调用数、总时长。
- 取消信号只携带运行标识；执行方读取已存状态，并以短间隔检查弥补通知丢失。

## 6. DTO 约定

- 基于 Pydantic v2，统一 `ConfigDict(extra="forbid", frozen=True)`（请求类 `extra="forbid"`，响应类可 `frozen=True`）。
- 枚举值用稳定的字符串字面量（`snake_case`），新增值只能追加。
- 时间统一 `datetime`（UTC，带时区）；ID 统一 UUID 字符串。
- 分页统一 `Page[T]`：`items` + `next_cursor` + `total`（可选）。
- 错误统一经 `errors.py`：`code`（稳定）、`message`、`retryable`、`details`。

## 7. 变更流程

1. 在 `contracts/README.md` 记录变更提案：动机、影响域、兼容性判断。
2. 生产方提交契约 + 样例；调用方逐一确认兼容（PR 中留痕）。
3. 同步更新 `devtools/fakes`、`test-fixtures/*`、`integration-tests/contract`。
4. `ci-contracts.yml` 通过后，其他域流水线才允许合并。
5. 破坏性变更提升契约版本，并在根 `CHANGELOG.md` 留档。

## 8. 单元测试

```powershell
uv run pytest src/pyknora/contracts/tests
```

- `conftest.py`：固定 UUID、固定时间、样例 DTO 夹具（纯内存，无 DB/网络）。
- `test_enums.py`：枚举值与架构一致；新增值不改变既有值。
- `test_dto_shapes.py`：必填/可选字段、拒绝未知字段、序列化往返。
- `test_ports.py`：端口签名与 `devtools/fakes` 实现一致（`inspect.signature` 比对 + 结构匹配）。

**验收标准：** 上述测试全绿；`import-linter` 无 contracts 指向业务域的边；OpenAPI 快照无未登记变化。

## 9. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D01–D03 | 冻结 p0.1：枚举、错误码、DTO、SSE 五类事件、12 端口、样例夹具 |
| D04–D11 | 只做向后兼容新增；四域按 Fake 并行 |
| D12–D24 | 联调期修正签名缺陷（需双评审），补齐契约回归快照 |
| D25–D27 | 冻结发布候选版本的契约快照，锁定 `p0.1` |
