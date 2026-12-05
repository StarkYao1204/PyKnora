# contracts · 跨模块的数据形状与端口

业务模块之间不互相 import，协作时用的数据形状（DTO、枚举）和端口（Protocol）全部定义在这里。`app/` 装配层与各模块都只依赖本目录的类型。

## 1. 规则

- 只放数据形状和端口签名，不放实现。
- 允许依赖 `pydantic` 与标准库；不依赖 FastAPI、SQLAlchemy，也不依赖任何 `pyknora.modules` / `pyknora.app` 包（`import-linter` 强制）。
- 本目录内部的依赖保持单向，新增引用时不要形成环。

## 2. 文件清单

| 文件 | 内容 |
| --- | --- |
| `common.py` | HTTP 通用形状：`ApiResponse`、`Page`、`Ack`、`CsrfView`、`HealthView`，以及统一的时间类型 `Time` |
| `enums.py` | 全部统一枚举：角色、账号状态、任务与版本状态、入库阶段、索引代次状态、错误相关枚举等 |
| `errors.py` | `ApiError`、`FailureView`、`FieldError`、`ErrorEnvelope`；`ErrorCode` 到 HTTP 状态的映射；`DomainError`；`details` 的公开字段白名单 |
| `identity.py` | 登录 / 会话 / 注册视图，`AuthPrincipal`、`AuthContext`、`AuthorizedScope`，工作区与成员视图，`KbAccess`；端口 `AuthzPort`、`ChatScopePort`、`KnowledgeScopePort` |
| `runtime.py` | `ExecutionBudget`、`RunStartSpec` / `RunOutcome` / `RunView`、`AuditEventInput` / `AuditEventView`、`CancelSignal`；端口 `RunPort`、`AuditPort` |
| `models.py` | `ModelConfigInput`、`ProbeResult`、`ModelConfigView` 及聚合视图、`ModelRuntime`、`EmbeddingMigrationPlan`、`EmbeddingBatch`；端口 `ModelConfigPort`、`ModelProviderPort` |
| `knowledge.py` | `VersionRef` / `SourceRef` / `SourceLocator`、`AttemptRef`、`JobPayloadV1`、`SourceExcerpt`、`ActiveScope`、`VersionDecision`，知识库 / 文档 / 版本视图；端口 `ContentReader`、`ContentMaintenance`、`VersionJudgePort`、`PublishPort`、`VersionStatusPort` |
| `ingestion.py` | `chunk_id_for`、`ParsedPage` / `ParsedContent`、`UploadAcceptedResponse`、`JobStatusView`、`TextChunk`、`ChunkPolicy`；端口 `DocumentParser`、`Chunker`、`OcrPort`、`VisionPort`，异常 `RecognitionUnavailable` |
| `retrieval.py` | `SearchEntry`、`Evidence`、`CitationView`、`ConfigFingerprint`、`GenerationRef` / `GenerationView`、`ValidationReport`、`MigrationLogEntry`、`EmbeddingMigrationView`、`RetrievalQuerySettings`、`IndexBuildSettings`、`RetrievalSettingsView`、`IndexRebuildPlan`；端口 `IndexWritePort`、`IndexCleanupPort`、`GenerationPort`、`RetrievalPort` |
| `qa.py` | `ConversationView` / `ConversationPage`、`ConversationRenameInput`、`MessageView` / `MessagePage`、`StageEvent` |

目录内的依赖方向：

```text
common → identity → runtime → models → knowledge → retrieval
errors 被 runtime / models 引用；ingestion 与 qa 只依赖 common / enums（ingestion 另用 identity 的 AuthContext）
```

## 3. 几个关键形状

- **`JobPayloadV1`**：所有后台任务的载荷。按 `job_type` 校验必填的归属字段（入库需要文档与版本，清理 / 迁移 / 重建只需要知识库），拒绝未知字段。
- **`UploadAcceptedResponse`**：上传受理结果。`job_status` 为 `QUEUED`（新任务）或 `SKIPPED`（幂等命中）；`note` 是给用户的说明。
- **`RetrievalQuerySettings` / `IndexBuildSettings`**：工作区的查询期与索引期参数，前者保存即生效，后者需要重建索引。
- **`DomainError`**：业务错误的统一载体，`code` 决定 HTTP 状态；`retryable=True` 的错误会让后台任务自动重试。

## 4. 修改注意

- 这些类型被多个模块引用，改动会影响所有使用方：新增尽量只加可选字段；改名或改语义要同步修改全部使用处，编译期由 `ruff` 与测试兜底。
- 新增错误码要同时补 `ERROR_HTTP_STATUS` 映射；需要向客户端公开 `details` 字段的，登记到 `ERROR_DETAILS_WHITELIST`。
- 与任务相关的枚举值有对应的分发逻辑（`app/jobs.py`、`PostgresJobControl.claim`），新增时一并处理。

## 5. 测试

```powershell
uv run pytest src/pyknora/contracts
```
