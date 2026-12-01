# 模块映射：M1–M8 → 四域 → 契约与场景

> 依据 `docs/architecture/overview.md` §1.2、§5、§8。模块是业务能力划分；四域是并行开发与目录划分。

## 1. 模块 × 域 × 切片

| 模块 | 主要职责 | 所属域 | 切片 | P0 波次 | 场景 |
| --- | --- | --- | --- | --- | --- |
| M1 身份与租户隔离 | 登录登出、多租户成员、三角色、知识库资源权限 | A | `identity`、`tenancy` | 第一波 | s01 |
| M2 模型配置与推理网关 | 三类配置、LangChain 聊天、云 Embedding/Rerank、真实探测、凭据加密、推理取消 | A（配置）+ C（推理） | `model_config`；`providers` | 第一波 | s07、s05 |
| M3 知识库与文档生命周期 | 名称唯一、状态筛选、批量操作、版本切换、删除协调 | B | `catalog`、`documents` | 第一波（覆盖/批量属第二波） | s01、s02 |
| M4 合规采集与解析入库 | URL 合规确认、解析、云 OCR、多模态降级、二次审核、页码归档、双索引写入 | B（入库）+ D（质量） | `ingestion`、`url_import`；`vision`、`review` | 第一波（URL 属第二波） | s02、s03、s04 |
| M5 混合检索与来源定位 | 授权过滤、双路召回、融合、重排、硬阈值 | C | `retrieval` | 第一波 | s05 |
| M6 可信问答与引用核验 | LangGraph 改写/检索/判断/生成、引用核验、流式 | C | `qa`、`citations` | 第一波 | s05、s06 |
| M7 运行控制与安全审计 | 追踪 ID、执行限额、跨实例取消、脱敏日志、终态 | A | `runtime_control`、`ops` | 第一波（异常追踪属第二波） | s06 |
| M8 存量迁移与离线评测 | 资产映射、导入核对、质量评测、上线报告 | B（迁移）+ D（评测） | `migration`；`evaluation` | 第二波 | s08 |

## 2. 模块契约（对外的能力名）

| 模块 | 契约 |
| --- | --- |
| M1 | 登录及成员管理 REST；`AuthzPort` 返回 `AuthContext`（租户、用户、角色、资源范围） |
| M2 | 模型配置 CRUD 与连通测试；`stream_chat` / `embed_texts` / `rerank` / `probe` |
| M3 | 知识库和文档管理 REST；任务登记；版本发布；访问撤销 |
| M4 | 文件、URL 及清理任务；进度、识别来源、复核结果、可读错误、索引就绪状态 |
| M5 | `hybrid_search(scope, query, top_k, budget)` → 候选证据 / 拒答 / 错误类别 |
| M6 | 会话及取消 REST；问答 SSE；引用预览接口 |
| M7 | 执行上下文、取消接口、状态终结、审计查询 |
| M8 | 独立命令与流水线，调用授权接口及入库任务 |

## 3. 跨域端口（实现方 → 调用方）

| 端口 | 实现方 | 调用方 | 方法 / 用途 |
| --- | --- | --- | --- |
| `AuthzPort` | A | B、C | 校验主体对资源权限，返回 `AuthorizedScope` |
| `ModelConfigPort` | A | B、C | 取租户当前启用的三类模型配置（`ModelRuntime`） |
| `RunPort` | A | C（B 可选） | 创建/推进/终结运行，登记审计 |
| `ContentReader` | B | C | 读取已发布版本切片与 `SourceRef` |
| `ContentMaintenance` | B | A | 覆盖/删除后的内容侧维护 |
| `IngestTaskPort` | B | B、A | 投递入库任务（`JobPayloadV1`） |
| `PageQualityPort` | D | B | 页级质量决策 |
| `VisionPort` | D | B | 页图结构化转录 |
| `ChatScopePort` | C | A | 会话归属与可访问知识库范围 |
| `ModelProviderPort` | C | A | 三类模型真实探测 |
| `RetrievalPort` | C | C、D | `hybrid_search` |
| `IndexWritePort` | C | B | 写入向量与关键词索引 |

## 4. 协作链路

1. **入库**：M3 登记文档 → M4 任务执行（解析/OCR/降级/复核）→ 调 M2 的 `embed_texts` → `IndexWritePort` 写双索引 → M3 事务发布并切 `active_version_id`。
2. **问答**：M1 生成授权上下文 → M6 LangGraph → M5 `hybrid_search`（内部调 `embed_texts` 与 `rerank`）→ M2 `stream_chat` → SSE → 引用绑定。
3. **取消**：M6 记录取消意图（M7 的 `RunPort`）→ `LISTEN/NOTIFY` → 执行进程终止图与上游调用 → 唯一终态。

## 5. 任务清单

| 任务 | 域 | 触发 | 并发/预算 |
| --- | --- | --- | --- |
| `knowledge.ingest_document` | B | 上传 / 覆盖 / 重试 | 按租户与文档版本串行 |
| `knowledge.fetch_url` | B | 管理员确认后 | 独立额度 |
| `knowledge.rebuild_index` | B | 覆盖 / 删除 | 独立额度 |
| `platform.cleanup_workspace` | A | 运维清理 | 独立额度 |
| `platform.expire_sessions` | A | 定时 | — |
| `quality.vision_review` | D | 批量复核（可选） | 独立额度 |
| `quality.eval_run` | D | 离线评测（可选） | 独立额度 |

任务载荷统一 `JobPayloadV1`：`workspace_id`、`kb_id`、`doc_id`、`version_id`、`attempt_id`、`idempotency_key`。
