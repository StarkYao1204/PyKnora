# 模块映射：M1–M8 → 四域 → 契约与场景

> 依据 `docs/architecture/overview.md`、`01-统一接口契约.md`、`02-统一数据与字段规范.md`。
> 模块是业务能力；四域是并行开发与目录划分。

## 1. 模块 × 域 × 切片

| 模块 | 主要职责 | 所属域 | 切片 | 波次 | 场景 |
| --- | --- | --- | --- | --- | --- |
| M1 身份与租户隔离 | 登录登出、多租户成员、三角色、库授权 | A | `identity`、`tenancy` | 第一波 | s01 |
| M2 模型配置与推理网关 | 三类配置、LangChain 聊天、云 Embedding/Rerank、探测、凭据加密 | A（配置）+ C（推理） | `model_config`；`providers` | 第一波 | s07、s05 |
| M3 知识库与文档生命周期 | 名称唯一、状态筛选、批量、版本切换、删除协调 | B | `catalog`、`documents` | 第一波（覆盖/批量属第二波） | s01、s02 |
| M4 合规采集与解析入库 | URL 合规确认、解析、云 OCR、多模态降级、二次审核、双索引写入 | B（入库）+ D（质量） | `ingestion`、`url_import`；`vision`、`review` | 第一波（URL 属第二波） | s02、s03、s04 |
| M5 混合检索与来源定位 | 授权过滤、双路召回、融合、Rerank、硬阈值 | C | `retrieval` | 第一波 | s05 |
| M6 可信问答与引用核验 | LangGraph 编排、SSE、引用核验 | C | `qa`、`citations` | 第一波 | s05、s06 |
| M7 运行控制与安全审计 | 追踪 ID、限额、跨实例取消、脱敏审计 | A | `runtime_control`、`ops` | 第一波 | s06 |
| M8 存量迁移与离线评测 | 资产映射、导入核对、评测与上线报告 | B（迁移）+ D（评测） | `migration`；`evaluation` | 第二波 | s08 |

## 2. 模块契约（对外能力）

| 模块 | 契约 |
| --- | --- |
| M1 | 登录/成员/授权 REST；`AuthzPort` → `AuthContext` / `AuthorizedScope` |
| M2 | 配置 CRUD 与探测；`stream_chat` / `embed_texts` / `rerank` / `probe` |
| M3 | 知识库与文档 REST；任务登记；版本发布指针；访问撤销 |
| M4 | 文件/URL/清理任务；进度、识别来源、复核结果、错误、索引就绪 |
| M5 | `hybrid_search(scope, query, budget)` → `Evidence[]` |
| M6 | 会话/取消/消息 REST；SSE；引用预览 |
| M7 | `RunPort`（start/finish/cancel_requested/audit）；审计查询 |
| M8 | 迁移 CLI 与评测 CLI |

## 3. 跨域端口（与 `contracts/README.md` §4 一致）

| 端口 | 生产 → 调用 | 关键方法 |
| --- | --- | --- |
| `AuthzPort` | A → B/C | `resolve`、`require_kbs`、`recheck_actor`、`grant_creator` |
| `ModelConfigPort` | A → B/C | `get_runtime` |
| `RunPort` | A → B/C | `start`、`finish`、`cancel_requested`、`audit` |
| `ChatScopePort` | C → A | `assert_owner` |
| `KnowledgeScopePort` | B → A | `find_active_kbs` |
| `ContentReader` | B → C | `active_scope`、`get_excerpt` |
| `ContentMaintenance` | B → A | `schedule_workspace_cleanup` |
| `ModelProviderPort` | C → A/B | `probe`、`stream_chat`、`embed_texts`、`rerank` |
| `IndexWritePort` | C → B | `upsert_pending`、`delete_version` |
| `RetrievalPort` | C → C/D | `hybrid_search` |
| `PageQualityPort` | D → B | `review_ocr`、`review_vision` |
| `VisionPort` | D → B | `recognize` |

## 4. 协作链路

1. **入库**：B 登记文档与任务（同事务入队 `JobPayloadV1`）→ Worker 解析/OCR → `PageQualityPort` → `VisionPort` → `ModelProviderPort.embed_texts` → `IndexWritePort.upsert_pending` → B 事务切换 `active_version_id`。
2. **问答**：A 生成 `AuthContext` → C 校验会话与库 → `ContentReader.active_scope` → `RetrievalPort.hybrid_search`（内部 `embed_texts` + `rerank`）→ `stream_chat` → SSE → `citation_bindings`。
3. **取消**：`RunPort` 记录意图 → `LISTEN/NOTIFY(run_id)` → 执行端重读 → 终止图与上游 → 唯一终态。

## 5. 任务类型（`JobType`）

| JobType | 说明 | Worker |
| --- | --- | --- |
| `INGEST_FILE` | 本地文件解析入库 | B |
| `FETCH_URL` | URL 抓取、归档、入库 | B |
| `CLEANUP_VERSION` / `CLEANUP_DOCUMENT` / `CLEANUP_KB` / `CLEANUP_WORKSPACE` | 版本/文档/知识库/工作区清理 | B（工作区由 A 触发） |

任务载荷 `JobPayloadV1` 只放 ID 与引用；业务记录与入队同事务；重放复用当前尝试。
