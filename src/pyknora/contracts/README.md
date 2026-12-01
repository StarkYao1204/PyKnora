# contracts · 跨域契约（冻结区）

> 契约版本：**p0.1**（阶段 1 冻结）
> **唯一依据：** [`docs/contracts/01-统一接口契约.md`](../../../docs/contracts/01-统一接口契约.md) 与 [`02-统一数据与字段规范.md`](../../../docs/contracts/02-统一数据与字段规范.md)。本目录实现与它们逐字一致。
> 归属：四人共管；变更需「生产方 + 全部直接调用方」评审。兼容窗口：同主版本只做向后兼容新增。

## 1. 职责

`contracts/` 是四域之间**唯一**的共享面：DTO、枚举、错误、SSE 事件、跨域端口。不含业务实现，不 import 任何域。

允许依赖：`pydantic`、标准库（`enum` / `typing` / `uuid` / `datetime`）。
禁止依赖：FastAPI、SQLAlchemy、LangChain、任何 `pyknora.*` 业务包。

## 2. 文件清单

| 文件 | 内容 | 主要使用方 |
| --- | --- | --- |
| `version.py` | 契约版本 `CONTRACT_VERSION = "p0.1"` | 全部 |
| `enums.py` | 全部统一枚举（见 §3） | 全部 |
| `errors.py` | `ApiError`、`FailureView`、错误码常量、`DomainError` | 全部 |
| `common.py` | `ApiResponse`、`Page`、`Ack`、`HealthView`、`CsrfView` | api / worker |
| `auth.py` | `LoginInput`、`SessionView`、`UserView`、`WorkspaceView`、`MemberView`、`KbGrantView`、`AuthPrincipal`、`AuthContext`、`AuthorizedScope` | A / B / C |
| `model_config.py` | `ModelConfigInput/View`、`ModelConfigSlotsView`、`ProbeResult`、`ModelRuntime`、`EmbeddingMigrationPlan` | A / C |
| `runtime.py` | `ExecutionBudget`、`ExecutionContext`、`RunStartSpec`、`RunOutcome`、`RunView`、`CancelView`、`AuditEventInput/View`、`CancelSignal` | A / B / C |
| `knowledge.py` | `KbView`、`DocumentView`、`VersionStatus`、`IngestionJobView`、`DeletionJobView`、`UrlImportView`、`SourceRef`、`SourceLocator`、`SourceExcerpt`、`AttemptRef`、`JobPayloadV1`、`ActiveScope` | B / C / D |
| `qa.py` | `ChatSessionView`、`ChatQuestionInput`、`ChatMessageView`、`CitationView`、`CitationPreview`、`Evidence`、`SearchEntry`、`EmbeddingBatch`、`RankedCandidate` | C |
| `sse.py` | `SseStarted`、`SseDelta`、`SseCitation`、`SseError`、`SseFinished` | C / A |
| `quality.py` | `PageInput`、`PageCandidate`、`QualityPolicyRef`、`PageReviewDecision`、`EvalCase`、`EvalReport` | B / D |
| `ports.py` | 12 个跨域 `Protocol` 端口（见 §4） | 全部 |

## 3. 统一枚举（`enums.py`，值大小写固定）

| 枚举 | 取值 |
| --- | --- |
| `Role` | `WORKSPACE_ADMIN` / `CONTRIBUTOR` / `KNOWLEDGE_USER` |
| `GrantLevel` | `READ` / `WRITE` / `MANAGE` |
| `ModelType` | `CHAT` / `EMBEDDING` / `RERANK` |
| `ModelConfigStatus` | `DRAFT` / `ACTIVE` / `RETIRED` |
| `RunKind` | `CHAT` / `INGEST` / `URL_IMPORT` / `CLEANUP` / `MODEL_PROBE` / `MODEL_CONFIG` / `MIGRATION` |
| `RunStatus` | `RUNNING` / `COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT` |
| `SourceType` | `FILE` / `URL` |
| `RecognitionSource` | `NATIVE` / `OCR` / `VISION` |
| `VersionStatus` | `QUEUED` / `PARSING` / `READY` / `FAILED` |
| `JobStatus` | `QUEUED` / `RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED` |
| `IngestStage` | `QUEUED` / `FETCH` / `PARSE` / `OCR` / `OCR_REVIEW` / `VISION` / `VISION_REVIEW` / `CHUNK` / `EMBED` / `INDEX` / `PUBLISH` / `CLEANUP` / `DONE` |
| `UrlStatus` | `PENDING_CONFIRMATION` / `QUEUED` / `FETCHING` / `PROCESSING` / `DEDUPED` / `READY` / `REJECTED` / `FAILED` |
| `BatchOutcome` | `ACCEPTED` / `SKIPPED` / `REJECTED` |
| `JobType` | `INGEST_FILE` / `FETCH_URL` / `CLEANUP_VERSION` / `CLEANUP_DOCUMENT` / `CLEANUP_KB` / `CLEANUP_WORKSPACE` |
| `ReviewVerdict` | `PASS` / `FALLBACK` / `SKIP_BLANK` / `REJECT` |
| `AnswerKind` | `ANSWER` / `REFUSAL` / `PARTIAL` / `NONE` |
| `AuditOutcome` | `SUCCESS` / `DENIED` / `ERROR` |

## 4. 跨域端口（12 个，方法名与 01 §5 一致）

| # | 端口 | 生产 → 调用 | 方法 |
| --- | --- | --- | --- |
| 1 | `AuthzPort` | A → B/C | `resolve(principal, workspace_id, request_id)`、`require_kbs(ctx, kb_ids, action)`、`recheck_actor(workspace_id, user_id, kb_ids, action, tx?)`、`grant_creator(ctx, kb_id, tx)` |
| 2 | `ModelConfigPort` | A → B/C | `get_runtime(workspace_id, model_type, migration_plan?)` |
| 3 | `RunPort` | A → B/C | `start(spec, tx?)`、`finish(ctx, run_id, outcome, tx?)`、`cancel_requested(ctx, run_id)`、`audit(event, tx?)` |
| 4 | `ChatScopePort` | C → A | `assert_owner(workspace_id, session_id, user_id)` |
| 5 | `KnowledgeScopePort` | B → A | `find_active_kbs(workspace_id, kb_ids, tx?)` |
| 6 | `ContentReader` | B → C | `active_scope(scope, tx)`、`get_excerpt(ctx, source_ref)` |
| 7 | `ContentMaintenance` | B → A | `schedule_workspace_cleanup(ctx, workspace_id, tx)` |
| 8 | `ModelProviderPort` | C → A/B | `probe(runtime)`、`stream_chat(ctx, input, cancel)`、`embed_texts(ctx, texts, migration_plan?)`、`rerank(ctx, query, candidates)` |
| 9 | `IndexWritePort` | C → B | `upsert_pending(attempt, entries, tx, migration_plan?)`、`delete_version(ref, tx)` |
| 10 | `RetrievalPort` | C → C/D | `hybrid_search(scope, query, budget)` |
| 11 | `PageQualityPort` | D → B | `review_ocr(page, candidate, policy)`、`review_vision(page, candidate, policy)` |
| 12 | `VisionPort` | D → B | `recognize(ctx, page, budget)` |

**约定：**

- 端口只接受 DTO 与标量，不接受 ORM 对象、连接或框架对象。
- 涉及同一事务时显式传入 `tx`；外部调用必须带 `ExecutionContext` 与预算。
- 除端口与共享 DTO 外，各域通过本域公开接口读写。
- 端口签名变更 = 契约变更，必须同步 `devtools/fakes` 与 `integration-tests/contract`。

## 5. HTTP/SSE 与任务约定（跨域共享）

- 基础路径 `/api/v1`；成功 `{data, request_id}`；错误 `{error, request_id}`。
- SSE 事件：`run.started` / `answer.delta` / `answer.citation` / `run.error` / `run.finished`。
- 任务载荷 `JobPayloadV1`：`schema_version=1` + `job_type` + `workspace_id`/`job_id`/`request_id`/`actor_id`/`actor_type`/`expected_attempt_no`/`target_id` + 可选 `kb_id`/`document_id`/`version_id`/`url_import_id`。
- 取消通知只携带 `run_id`。

## 6. 变更流程

1. 在 `contracts/README.md` 记录提案：动机、影响域、兼容性判断。
2. 生产方提交契约 + 样例；调用方逐一确认（PR 留痕）。
3. 同步 `devtools/fakes`、`test-fixtures/*`、`integration-tests/contract`。
4. `ci-contracts.yml` 通过后，其他域流水线才允许合并。
5. 破坏性变更提升契约版本，并在根 `CHANGELOG.md` 留档。

## 7. 单元测试

```powershell
uv run pytest src/pyknora/contracts/tests
```

- `conftest.py`：固定 UUID、固定时间、样例 DTO。
- `test_enums.py`：枚举值与 02 完全一致，新增值不改变既有值。
- `test_dto_shapes.py`：必填/可选、拒绝未知字段、序列化往返、`ApiResponse` 包络。
- `test_ports.py`：端口签名与 `devtools/fakes` 一致。

## 8. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 1 | 冻结 p0.1：枚举、错误码、DTO、SSE、12 端口、样例夹具 |
| 阶段 2 | 只做向后兼容新增 |
| 阶段 3–4 | 联调修正（双评审），补齐契约回归快照 |
| 阶段 5 | 冻结候选版本契约快照 |
