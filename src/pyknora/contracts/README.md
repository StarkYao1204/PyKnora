# contracts · 跨模块契约

> **契约即代码：本目录是接口与数据形状的唯一来源。** 字段、枚举、接口路径与端口
> 签名由小组在开发过程中商定，讨论结论直接写进对应模块的契约文件（走 PR）；
> 仓库不维护字段规范文档。`devtools/compat/` 的早期镜像只是参考起点，不构成约束。
> 详见 [ADR-0002](../../../docs/adr/0002-contract-first.md) 与
> [COLLABORATION.md](../../../docs/COLLABORATION.md) §4。

## 1. 规则

- 模块之间**只**通过本目录的类型与端口协作；模块代码不 import 其他模块。
- 本目录只放数据形状（DTO / 枚举）和端口（Protocol），不放实现。
- 允许依赖：`pydantic`、标准库。禁止依赖：FastAPI、SQLAlchemy、LangChain、
  任何 `pyknora.modules` / `pyknora.app` 包。
- 契约内部依赖保持单向：`common → identity → runtime → models → knowledge → retrieval`，
  禁止环（`ingestion` 只依赖 `identity`）。

## 2. 文件清单

| 文件 | 归属模块 | 内容 |
| --- | --- | --- |
| `common.py` | 全员（组长维护） | `ApiResponse`、`Page`、`Ack`、`CsrfView`、`HealthView`、`Time` |
| `enums.py` | 全员（追加式） | 全部统一枚举 |
| `errors.py` | 全员（追加式） | `ApiError`、`FailureView`、错误码、`DomainError` |
| `identity.py` | M1 | 登录/成员/授权视图、`AuthPrincipal`/`AuthContext`/`AuthorizedScope`、`AuthzPort`/`ChatScopePort`/`KnowledgeScopePort` |
| `models.py` | M2 | `ModelConfig*`、`ProbeResult`、`ModelRuntime`、`EmbeddingMigrationPlan`、`EmbeddingBatch`、`ModelConfigPort`/`ModelProviderPort` |
| `knowledge.py` | M3 | `VersionRef`、`SourceRef`、`SourceLocator`、`ContentReader`/`ContentMaintenance` |
| `retrieval.py` | M5 | `SearchEntry`、`Evidence`、`IndexWritePort`/`RetrievalPort` |
| `runtime.py` | M7 | `ExecutionBudget`、`ExecutionContext`、`Run*`、`AuditEvent*`、`CancelSignal`、`RunPort` |
| `ingestion.py` | M4 | `PageQualityPort`、`VisionPort`（其余待开工时定稿） |
| `tests/` | 全员 | DTO 形状与枚举回归 |

## 3. 变更流程

1. 谁产出谁定义：改动只发生在**生产方模块**的契约文件里。
2. PR 里 @ 所有调用方评审；调用方在自己分支上同步适配。
3. 兼容优先：只增可选字段；改名/改形状/改语义必须与全部调用方共同评审。
4. 与 `devtools/compat` 镜像的关系：某模块契约统一定稿后，把该模块加进
   `devtools/compat/loader.py` 的 `ADOPTED_REAL_MODULES` 并删除对应镜像
   （详见该文件说明）。

## 4. 单元测试

```powershell
uv run pytest src/pyknora/contracts
```
