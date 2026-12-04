# contracts · 跨模块契约

> **契约即代码：本目录是接口与数据形状的唯一来源。** 字段、枚举与端口签名直接写进对应
> 模块的契约文件；`devtools/compat/` 的早期镜像只是参考起点。
> 详见 [ADR-0002](../../../docs/adr/0002-contract-first.md)。

## 1. 规则

- 模块之间**只**通过本目录的类型与端口协作；模块代码不 import 其他模块。
- 只放数据形状（DTO / 枚举）和端口（Protocol），不放实现。
- 允许依赖：`pydantic`、标准库。禁止依赖 FastAPI、SQLAlchemy、LangChain、任何
  `pyknora.modules` / `pyknora.app` 包。
- 契约内部依赖保持单向：`common → identity → runtime → models → knowledge → retrieval`；
  `ingestion` 只依赖 `identity` / `enums`。

## 2. 文件清单

| 文件 | 归属 | 内容 |
| --- | --- | --- |
| `common.py` | 全员 | `ApiResponse`、`Page`、`Ack`、`CsrfView`、`HealthView`、`Time` |
| `enums.py` | 全员（追加式） | 全部统一枚举（角色、状态、阶段、事件类型等） |
| `errors.py` | 全员（追加式） | `ApiError`、`FailureView`、错误码与 HTTP 映射、`DomainError` |
| `identity.py` | M1 | 登录/成员/授权视图、`AuthPrincipal` / `AuthContext` / `AuthorizedScope`、`AuthzPort` / `ChatScopePort` / `KnowledgeScopePort` |
| `models.py` | M2 | `ModelConfig*`、`ProbeResult`、`ModelRuntime`、`EmbeddingMigrationPlan`、`EmbeddingBatch`、`ModelConfigPort` / `ModelProviderPort` |
| `knowledge.py` | M3 | `VersionRef` / `SourceRef` / `SourceLocator`、`JobPayloadV1` / `AttemptRef`、`ContentReader` / `ContentMaintenance` / `VersionJudgePort` / `PublishPort` |
| `ingestion.py` | M4 | `ParsedContent` / `TextChunk` / `ChunkPolicy`、`OcrPort` / `VisionPort`、`RecognitionUnavailable`、`DocumentParser` |
| `retrieval.py` | M5 | `SearchEntry` / `Evidence` / `CitationView`、`IndexWritePort` / `IndexCleanupPort` / `GenerationPort`、`EmbeddingMigrationView` |
| `runtime.py` | M7 | `ExecutionBudget`、`Run*`、`AuditEvent*`、`CancelSignal`、`RunPort` / `AuditPort` |
| `tests/` | 全员 | DTO 形状、枚举与端口签名回归 |

## 3. 变更流程

1. 谁产出谁定义：改动只发生在**生产方模块**的契约文件里。
2. PR 里 @ 所有调用方评审；调用方在自己分支上同步适配。
3. 兼容优先：只增可选字段；改名/改形状/改语义必须与全部调用方共同评审。
4. 与 `devtools/compat` 的关系：模块契约统一定稿后，把该模块加进
   `devtools/compat/loader.py` 的 `ADOPTED_REAL_MODULES` 并删除对应镜像。

## 4. 单元测试

```powershell
uv run --frozen pytest src/pyknora/contracts
```
