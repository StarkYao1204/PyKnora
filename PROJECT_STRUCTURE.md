# PyKnora P0 项目文件结构设计

> **版本：** v1.0（已对齐，2026-12-01）
> **依据：** 《PyKnora 产品需求文档（PRD v1.5）》《PyKnora P0 系统架构》《PyKnora P0 开发任务分解》《并行开发规范》
> **范围：** 仅给出目录结构、模块职责、依赖方向、测试与并行开发约定，不包含业务实现代码与配置文件内容。
> **路径基准：** 目录树中的 `pyknora/` 指代码仓库根，即当前仓库根目录。
> **配套：** 技术选型、业务流程、权限矩阵与验收门槛以 [`docs/architecture/overview.md`](docs/architecture/overview.md)（P0 系统架构定稿）为准；本文只负责目录、依赖方向、测试策略与并行分工。

---

## 目录

1. [目录树](#1-目录树)
2. [模块依赖图](#2-模块依赖图)
3. [共享契约层清单](#3-共享契约层清单冻结区)
4. [测试策略表](#4-测试策略表)
5. [并行开发建议](#5-并行开发建议)
6. [输出前自检](#6-输出前自检)

---

## 1. 目录树

```text
pyknora/
├── README.md                                   # 项目定位、四域索引、快速开始入口
├── PROJECT_STRUCTURE.md                        # 本结构设计：冻结区、依赖规则、测试与分工
├── CHANGELOG.md                                # 契约版本、模块边界与验收口径变更记录
├── pyproject.toml                              # 唯一依赖与构建清单（共享工程配置）
├── uv.lock                                     # 依赖锁文件（团队统一版本）
├── .env.example                                # 运行配置样例（不含真实密钥）
├── .python-version                             # Python 版本锚点
├── Makefile                                    # 统一入口：test-<域>、lint、up、migrate、seed
├── dist/                                       # 构建产物：wheel / 覆盖率报告（git 忽略）
│
├── src/
│   └── pyknora/
│       ├── __init__.py                         # 包入口与版本号
│       ├── settings.py                         # 部署级配置模型（非业务规则）
│       │
│       ├── contracts/                          # 【冻结区】跨域唯一共享面，变更需四方评审
│       │   ├── README.md                       # 契约版本 p0.1、端口清单、变更流程
│       │   ├── version.py                      # 契约版本常量与兼容窗口
│       │   ├── enums.py                        # 角色、状态、阶段、审核结论等统一枚举
│       │   ├── errors.py                       # 错误码、ApiError、FailureView、DomainError
│       │   ├── common.py                       # ApiResponse、Page、Ack、健康视图
│       │   ├── auth.py                         # 登录、成员、库授权、AuthContext/AuthorizedScope
│       │   ├── model_config.py                 # 模型配置、探测、ModelRuntime、迁移计划
│       │   ├── runtime.py                      # 执行预算、运行终态、取消信号、审计事件
│       │   ├── knowledge.py                    # 知识库、文档版本、任务、URL、SourceRef/Locator
│       │   ├── qa.py                           # 会话、消息、检索证据、引用
│       │   ├── sse.py                          # run.started/answer.delta/answer.citation/run.error/run.finished 五类事件
│       │   ├── quality.py                      # 页输入、识别候选、审核决策、评测报告
│       │   ├── ports.py                        # 12 个跨域 Protocol 端口
│       │   └── tests/                          # 契约自测：字段、枚举、端口签名
│       │       ├── conftest.py                 # 固定 UUID/时间/样例夹具
│       │       ├── test_enums.py               # 枚举值与兼容性
│       │       ├── test_dto_shapes.py          # DTO 必填/可选/拒绝未知字段
│       │       └── test_ports.py               # 端口签名与 Fake 实现一致性
│       │
│       ├── shared/                             # 【半冻结区】共享基础设施，禁止放业务规则
│       │   ├── README.md                       # 允许内容、归属人与变更评审规则
│       │   ├── db/                             # 引擎、事务、Base、迁移约定
│       │   │   ├── engine.py                   # 连接池与数据库 URL 解析
│       │   │   ├── transaction.py              # 跨端口同事务连接封装
│       │   │   ├── base.py                     # 声明式 Base 与命名约定
│       │   │   └── tests/                      # 事务回滚、连接隔离
│       │   ├── security/                       # 口令、CSRF、信封加密
│       │   │   ├── passwords.py                # 加盐哈希与校验
│       │   │   ├── csrf.py                     # CSRF 令牌签发与轮换
│       │   │   ├── envelope.py                 # 主密钥版本与 API Key 加解密
│       │   │   └── tests/                      # 脱敏、轮换、密钥版本
│       │   ├── observability/                  # 结构化日志、追踪、脱敏
│       │   │   ├── logging.py                  # request_id/run_id 字段化日志
│       │   │   ├── tracing.py                  # 运行链路追踪
│       │   │   ├── redaction.py                # 密钥、正文、Cookie 脱敏规则
│       │   │   └── tests/                      # 敏感字段不落日志
│       │   ├── storage/                        # 私有原件卷读写
│       │   │   ├── volume.py                   # 租户/版本目录与安全路径
│       │   │   ├── hashing.py                  # 原件 sha256 与校验
│       │   │   └── tests/                      # 路径越界、暂存回收
│       │   ├── web/                            # HTTP 通用能力
│       │   │   ├── idempotency.py              # 幂等键与请求指纹
│       │   │   ├── pagination.py               # 游标分页编解码
│       │   │   ├── errors.py                   # DomainError 到 HTTP/SSE 的映射
│       │   │   └── tests/                      # 409/403/410 映射
│       │   ├── testing/                        # 通用测试支撑（Fake 基类、时钟、工厂）
│       │   │   ├── clock.py                     # 可控时钟
│       │   │   ├── factories.py                 # 双租户/文档/消息工厂
│       │   │   ├── port_fakes.py                # 端口 Fake 的公共基类
│       │   │   └── tests/                       # 支撑设施自测
│       │   └── tests/                          # 共享层跨能力冒烟
│       │
│       ├── platform/                           # 【A 域】M1 身份租户、M2 配置、M7 运行控制
│       │   ├── MODULE.md                       # A 域边界、端口、任务、测试命令、复核人
│       │   ├── router.py                       # 域路由汇总
│       │   ├── identity/                       # 登录、会话、CSRF
│       │   │   ├── README.md                   # 切片职责与依赖
│       │   │   ├── api.py                      # HTTP 控制器：/auth/*
│       │   │   ├── service.py                  # 登录、登出、会话生命周期
│       │   │   ├── repository.py               # users/auth_sessions 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   └── tests/                      # 切片单测：Fake + 临时 schema
│       │   │       ├── conftest.py             # 切片夹具
│       │   │       ├── test_login.py           # 成功、失败、会话建立
│       │   │       └── test_session_csrf.py    # 轮换、过期、CSRF 拒绝
│       │   ├── tenancy/                        # 工作区、成员、三角色、库级授权
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /workspaces、成员与 grants
│       │   │   ├── service.py                  # 角色与授权矩阵
│       │   │   ├── repository.py               # members/kb_access 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   └── tests/                      # 跨租户、撤权、角色变更
│       │   │       ├── conftest.py
│       │   │       ├── test_membership.py
│       │   │       └── test_kb_grants.py
│       │   ├── model_config/                   # 三类模型配置、加密、探测、启用
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /model-configs 与 probe/activation
│       │   │   ├── service.py                  # 配置版本、探测指纹、启用规则
│       │   │   ├── repository.py               # model_configs 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   ├── crypto.py                   # 信封加密调用适配
│       │   │   └── tests/                      # 掩码、无效配置拦截、双租户隔离
│       │   │       ├── conftest.py
│       │   │       ├── test_config_versions.py
│       │   │       └── test_probe_activation.py
│       │   ├── runtime_control/                # 运行记录、限额、取消、审计
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /runs、/audit-events、cancel
│       │   │   ├── service.py                  # 唯一终态、限额、取消意图
│       │   │   ├── repository.py               # runs/audit_events 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   ├── cancellation.py             # LISTEN/NOTIFY 与补读
│       │   │   └── tests/                      # 竞态、丢通知、脱敏
│       │   │       ├── conftest.py
│       │   │       ├── test_run_terminal_state.py
│       │   │       └── test_cancel_notify.py
│       │   ├── ops/                            # 受控运维：建号、建租户、工作区清理
│       │   │   ├── README.md
│       │   │   ├── api.py                      # 运维入口
│       │   │   ├── service.py                  # 最小必要运维动作
│       │   │   └── tests/                      # 权限与保留策略
│       │   ├── adapters/                       # A 对外提供的端口实现
│       │   │   ├── authz.py                    # AuthzPort
│       │   │   ├── model_config.py             # ModelConfigPort
│       │   │   ├── run.py                      # RunPort
│       │   │   └── tests/                      # 端口契约一致性
│       │   └── tests/                          # A 域跨切片测试
│       │       ├── conftest.py
│       │       └── test_cross_slice_permissions.py
│       │
│       ├── knowledge/                          # 【B 域】M3 知识资产、M4 入库、M8 迁移
│       │   ├── MODULE.md                       # B 域边界、端口、任务、测试命令
│       │   ├── router.py                       # 域路由汇总
│       │   ├── catalog/                        # 知识库 CRUD、同租户名称唯一
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /knowledge-bases
│       │   │   ├── service.py                  # 创建/编辑/删除协调
│       │   │   ├── repository.py               # knowledge_bases 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   └── tests/                      # 重名、级联删除登记
│       │   ├── documents/                      # 文档元数据、状态、批量、下载、覆盖
│       │   │   ├── README.md
│       │   │   ├── api.py                      # 上传、列表、状态、批量、下载
│       │   │   ├── service.py                  # 状态机与覆盖更新
│       │   │   ├── repository.py               # documents/versions 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   └── tests/                      # 30MB、五格式、覆盖、重试、删除
│       │   ├── ingestion/                      # 解析→OCR→降级→切片→索引→发布
│       │   │   ├── README.md
│       │   │   ├── pipeline.py                 # 单次尝试的流程编排
│       │   │   ├── publisher.py                # 双索引就绪后原子切换版本
│       │   │   ├── worker_tasks.py             # Procrastinate 任务定义
│       │   │   ├── parsers/                    # 五类格式解析
│       │   │   │   ├── pdf.py                  # PDF 文本层与页号
│       │   │   │   ├── docx.py                 # DOCX 章节路径
│       │   │   │   ├── text.py                 # TXT 行号锚点
│       │   │   │   ├── html.py                 # HTML/网页正文清洗
│       │   │   │   ├── detect.py               # 扩展名/真实类型/空文件校验
│       │   │   │   └── tests/                  # 解析边界与损坏文件
│       │   │   ├── ocr/                        # B 负责调用的云 OCR
│       │   │   │   ├── client.py               # OCR 请求、超时、错误分类
│       │   │   │   └── tests/                  # 直通、失败、页码映射
│       │   │   └── tests/                      # 发布、重试、降级接入、幂等
│       │   ├── url_import/                     # 单 URL 提交、确认、合规、归档、去重
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /url-imports 与 confirmation
│       │   │   ├── service.py                  # 状态机与人工确认
│       │   │   ├── repository.py               # url_imports 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   ├── policy.py                   # 白名单、robots、许可、出站
│       │   │   ├── fetcher.py                  # 抓取、重定向复核、归档
│       │   │   └── tests/                      # SSRF、白名单、去重、确认留痕
│       │   ├── migration/                      # WeKnora plan/apply/verify
│       │   │   ├── README.md
│       │   │   ├── cli.py                      # 迁移命令入口
│       │   │   ├── plan.py                     # 源端清单与差异报告
│       │   │   ├── apply.py                    # 幂等导入
│       │   │   ├── verify.py                   # 计数、哈希、角色、抽样问答
│       │   │   └── tests/                      # 重跑、异常清单、映射
│       │   ├── adapters/                       # B 对外提供的端口实现
│       │   │   ├── content_reader.py           # ContentReader
│       │   │   ├── content_maintenance.py      # ContentMaintenance
│       │   │   ├── ingest_task.py              # 入库任务投递（Procrastinate JobPayloadV1）
│       │   │   └── tests/                      # 端口契约一致性
│       │   └── tests/                          # B 域跨切片测试
│       │       ├── conftest.py
│       │       └── test_lifecycle_publish.py
│       │
│       ├── rag/                                # 【C 域】M2 推理、M5 检索、M6 问答
│       │   ├── MODULE.md                       # C 域边界、端口、任务、测试命令
│       │   ├── router.py                       # 域路由汇总
│       │   ├── providers/                      # DeepSeek / Embedding / Rerank 适配
│       │   │   ├── README.md
│       │   │   ├── chat.py                     # LangChain 聊天流与关闭
│       │   │   ├── embeddings.py               # 批量、维度、顺序校验
│       │   │   ├── rerank.py                   # 候选身份与有限评分
│       │   │   ├── probe.py                    # 三类真实探测
│       │   │   ├── errors.py                   # 超时/限流/鉴权归一
│       │   │   └── tests/                      # 分片、取消、异常、维度
│       │   ├── retrieval/                      # 双路召回、融合、Rerank、硬阈值
│       │   │   ├── README.md
│       │   │   ├── service.py                  # RetrievalPort 实现
│       │   │   ├── vector.py                   # pgvector 余弦检索
│       │   │   ├── keyword.py                  # Jieba + tsvector/GIN
│       │   │   ├── fusion.py                   # 候选去重与融合
│       │   │   ├── index_writer.py             # IndexWritePort 实现
│       │   │   ├── ddl.sql                     # 检索表/索引 DDL 参考
│       │   │   └── tests/                      # 租户/库/版本过滤、阈值
│       │   ├── qa/                             # 会话、LangGraph、SSE、取消
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /chat-sessions、message-streams
│       │   │   ├── service.py                  # 会话与消息编排
│       │   │   ├── repository.py               # chat_sessions/chat_messages 读写
│       │   │   ├── models.py                   # 本切片表定义
│       │   │   ├── graph.py                    # LangGraph 图定义
│       │   │   ├── nodes.py                    # 改写/检索/判断/生成节点
│       │   │   ├── sse.py                      # 事件序列与终态
│       │   │   ├── cancellation.py             # 取消传播与部分内容保留
│       │   │   └── tests/                      # 拒答、冲突、取消、SSE 顺序
│       │   ├── citations/                      # 引用绑定、预览、二次鉴权
│       │   │   ├── README.md
│       │   │   ├── api.py                      # /citations/{id}
│       │   │   ├── service.py                  # 编号绑定与失效处理
│       │   │   ├── repository.py               # citation_bindings 读写
│       │   │   └── tests/                      # 伪造编号、撤权、覆盖后失效
│       │   ├── adapters/                       # C 对外/内部端口实现
│       │   │   ├── model_provider.py           # ModelProviderPort
│       │   │   ├── retrieval.py                # RetrievalPort 装配
│       │   │   ├── index_write.py              # IndexWritePort 装配
│       │   │   ├── chat_scope.py               # ChatScopePort
│       │   │   └── tests/                      # 端口契约一致性
│       │   └── tests/                          # C 域跨切片测试
│       │       ├── conftest.py
│       │       └── test_qa_citation_flow.py
│       │
│       ├── quality/                            # 【D 域】M4 识别质量、M8 评测
│       │   ├── MODULE.md                       # D 域边界、端口、任务、测试命令
│       │   ├── vision/                         # 云多模态适配与出站
│       │   │   ├── README.md
│       │   │   ├── adapter.py                  # VisionPort 实现
│       │   │   ├── egress.py                   # 租户出站与页图最小化
│       │   │   └── tests/                      # 结构化转录、失败分类、预算
│       │   ├── review/                         # OCR 初检与多模态二次复核
│       │   │   ├── README.md
│       │   │   ├── policy.py                   # 按文档类型的阈值与版本
│       │   │   ├── ocr_review.py               # 初检：PASS/FALLBACK/SKIP_BLANK
│       │   │   ├── vision_review.py            # 复核：PASS/REJECT
│       │   │   ├── adapters.py                 # PageQualityPort 实现
│       │   │   └── tests/                      # 短页、空白、乱码、原页不对应
│       │   ├── evaluation/                     # 离线评测与发布门禁
│       │   │   ├── README.md
│       │   │   ├── cli.py                      # 评测命令入口
│       │   │   ├── runner.py                   # 按场景执行 REST/SSE
│       │   │   ├── metrics.py                  # Recall@K、引用、拒答、TTFT
│       │   │   ├── report.py                   # EvalReport 与失败明细
│       │   │   ├── datasets/                   # 数据版本清单（不放大文件）
│       │   │   └── tests/                      # 指标口径、门禁判定
│       │   └── tests/                          # D 域跨切片测试
│       │       ├── conftest.py
│       │       └── test_review_paths.py
│       │
│       ├── app/                                # 【装配层】FastAPI 与依赖注入
│       │   ├── main.py                         # 应用工厂与生命周期
│       │   ├── container.py                    # 端口实现注入（真实/Fake）
│       │   ├── routers.py                      # 汇总四域路由
│       │   ├── error_handlers.py               # DomainError→HTTP/SSE
│       │   ├── health.py                       # live/ready 探针
│       │   └── tests/                          # 装配冒烟、Fake 拒绝生产启动
│       │       ├── conftest.py
│       │       └── test_app_boot.py
│       │
│       ├── worker/                             # 【装配层】Procrastinate Worker
│       │   ├── app.py                          # Worker 应用入口
│       │   ├── registry.py                     # 按配置注册任务实现
│       │   ├── tasks.py                        # 汇总各域任务定义
│       │   └── tests/                          # 任务注册、重放、终态
│       │       ├── conftest.py
│       │       └── test_task_registry.py
│       │
│       └── devtools/                           # 【仅开发/测试】Fake 与种子
│           ├── README.md                       # 使用范围、禁止进入生产的校验
│           ├── fakes/                          # 各端口确定性 Fake
│           │   ├── authz.py                    # AuthzPort Fake
│           │   ├── model_provider.py           # 聊天/Embedding/Rerank Fake
│           │   ├── content_reader.py           # 已发布内容 Fake
│           │   ├── quality.py                  # 审核决策 Fake
│           │   ├── vision.py                   # 多模态候选 Fake
│           │   └── runs.py                     # 运行/审计 Fake
│           ├── seeds/                          # 双租户、三角色、V1/V2 种子
│           │   ├── tenants.py
│           │   ├── documents.py
│           │   └── chat.py
│           └── tests/                          # Fake 与真实端口契约一致性
│               ├── test_fake_port_contracts.py
│               └── test_seed_invariants.py
│
├── migrations/                                 # 数据库迁移（A 合并，B/C 提交）
│   ├── env.py                                  # 统一 metadata 入口，导入各域 models
│   ├── script.py.mako                          # 迁移模板
│   └── versions/                               # 0001_a_… / 0100_b_… / 0200_c_…
│
├── integration-tests/                          # 顶层集成/E2E：按场景组织，不按模块
│   ├── README.md                               # 场景清单、拉起方式、门禁口径
│   ├── conftest.py                             # 登录、建租户、上传、SSE 消费夹具
│   ├── contract/                               # 契约回归：OpenAPI、SSE、任务载荷
│   │   ├── test_openapi_snapshot.py
│   │   ├── test_sse_event_order.py
│   │   └── test_job_payload.py
│   └── scenarios/
│       ├── s01_tenant_isolation/               # 跨租户登录/检索/直读/撤权
│       │   ├── README.md                       # 场景目标与验收编号
│       │   └── test_cross_tenant_access.py
│       ├── s02_file_ingest_publish/            # 五格式、覆盖、重试、级联删除
│       │   ├── README.md
│       │   └── test_ingest_publish_overwrite.py
│       ├── s03_ocr_fallback_review/            # 两类降级与二次复核
│       │   ├── README.md
│       │   └── test_ocr_fallback_review.py
│       ├── s04_url_import_compliance/          # 白名单、robots、SSRF、去重
│       │   ├── README.md
│       │   └── test_url_policy_archive.py
│       ├── s05_hybrid_qa_citation/             # 检索、拒答、引用、冲突
│       │   ├── README.md
│       │   └── test_hybrid_qa_citations.py
│       ├── s06_cancel_limits_audit/            # 取消、超限、唯一终态、审计
│       │   ├── README.md
│       │   └── test_cancel_limits_audit.py
│       ├── s07_model_config_probe/             # 双租户三类模型探测隔离
│       │   ├── README.md
│       │   └── test_model_probe_isolation.py
│       └── s08_migration_eval/                 # WeKnora 迁移与离线评测门禁
│           ├── README.md
│           └── test_migration_eval_gate.py
│
├── test-fixtures/                              # 跨模块共享测试数据（只读、版本化）
│   ├── README.md                               # 许可、脱敏、版本与更新负责人
│   ├── documents/                              # PDF/DOCX/TXT/MD/HTML 与扫描件
│   ├── web/                                    # 许可网页快照与 URL 样例
│   ├── tenants/                                # 双租户/三角色/撤权账号种子
│   ├── eval/                                   # 离线评测集与人工标注
│   └── migration/                              # WeKnora 脱敏样本与差异清单
│
├── mocks/                                      # 外部服务 HTTP 替身
│   ├── README.md                               # 与真实端口同构的响应/错误约定
│   ├── deepseek/                               # 聊天分片、超时、限流、取消
│   ├── embeddings/                             # 维度异常、批处理顺序
│   ├── rerank/                                 # 候选缺失、异常评分
│   ├── ocr/                                    # 直通、低质、失败、空白
│   └── vision/                                 # 成功、失败、复核不通过
│
├── docker/
│   ├── docker-compose.yml                      # 生产形态：nginx/api/worker/db
│   ├── docker-compose.test.yml                 # 集成测试依赖：pgvector/nginx/mocks
│   ├── Dockerfile.api                          # API 镜像
│   ├── Dockerfile.worker                       # Worker 镜像
│   └── nginx/nginx.conf                        # TLS、REST、SSE 关闭缓冲
│
├── scripts/                                    # 公共脚本：统一入口，避免各人自建命令
│   ├── bootstrap.ps1                           # 安装依赖、生成 .env、初始化库
│   ├── dev-api.ps1                             # 启动 API
│   ├── dev-worker.ps1                          # 启动 Worker
│   ├── test.ps1                                # test-<域> 分发
│   ├── lint.ps1                                # Ruff + import-linter
│   ├── migrate.ps1                             # 迁移执行与合并检查
│   ├── seed.ps1                                # 写入双租户种子
│   └── eval.ps1                                # 离线评测入口
│
├── docs/
│   ├── architecture/
│   │   ├── overview.md                         # 模块化单体 + Worker 拓扑
│   │   ├── module-map.md                       # M1–M8 与四域/任务的映射
│   │   └── data-ownership.md                   # 表归属、跨域端口读写边界
│   ├── adr/                                    # 架构决策记录
│   │   ├── 0000-template.md
│   │   ├── 0001-modular-monolith.md            # 为何不是微服务/任务 DAG
│   │   ├── 0002-contract-first.md              # 契约冻结与变更流程
│   │   └── 0003-db-ownership.md                # 单库多域与无跨域外键
│   ├── api/
│   │   ├── rest.md                             # REST 路径与权限总表
│   │   ├── sse.md                              # SSE 事件与取消语义
│   │   └── errors.md                           # 错误码与可重试性
│   ├── contracts/                              # 契约 p0.1 仓库内副本（唯一依据）
│   │   ├── README.md
│   │   ├── 01-统一接口契约.md
│   │   └── 02-统一数据与字段规范.md
│   └── modules/                                # 各 MODULE.md 的索引页
│
├── .github/
│   ├── CODEOWNERS                              # 目录级复核人，自动指派
│   └── workflows/
│       ├── ci-contracts.yml                    # 契约校验；触发全模块契约回归
│       ├── ci-platform.yml                     # A 域单测 + 结构门禁
│       ├── ci-knowledge.yml                    # B 域单测 + 解析样例
│       ├── ci-rag.yml                          # C 域单测 + 检索阈值样例
│       ├── ci-quality.yml                      # D 域单测 + 评测门禁
│       ├── ci-integration.yml                  # 场景集成测试（compose）
│       └── ci-release.yml                      # 同一候选版本七项上线门槛
│
└── .gitignore                                  # 忽略 .env、secrets、var、dist、缓存
```

> **统一的切片约定：** 每个功能切片固定包含 `README.md`、`api.py`（控制器）、`service.py`（业务编排）、`repository.py`（持久化）、`models.py`（本切片表定义）、`tests/`。切片之间通过本域 service 协作，不直接跨域 import。

---

## 2. 模块依赖图

### 2.1 静态依赖（编译期 import）

```mermaid
flowchart TD
    subgraph Assembly[装配层 · 可以依赖全部领域]
        APP[app<br/>FastAPI / DI / 路由汇总]
        WORKER[worker<br/>Procrastinate 入口]
    end

    subgraph Domains[业务域 · 互不 import]
        A[platform · A<br/>M1 / M2 配置 / M7]
        B[knowledge · B<br/>M3 / M4 入库 / M8 迁移]
        C[rag · C<br/>M2 推理 / M5 / M6]
        D[quality · D<br/>M4 识别质量 / M8 评测]
    end

    subgraph Shared[共享层]
        CON[contracts<br/>DTO / Enum / Error / Port]
        SH[shared<br/>db / security / storage / web]
    end

    APP --> A
    APP --> B
    APP --> C
    APP --> D
    WORKER --> A
    WORKER --> B
    WORKER --> C
    WORKER --> D

    A --> CON
    B --> CON
    C --> CON
    D --> CON
    A --> SH
    B --> SH
    C --> SH
    D --> SH

    DEV[devtools<br/>仅开发装配] --> CON
    DEV --> SH
    APP --> DEV
    WORKER --> DEV
```

**依赖方向是单向的**：`app / worker → 四域 → contracts / shared`。四域之间没有 import 边；`import-linter` 在 CI 中强制该规则。

### 2.2 运行期端口调用（不是 import）

```mermaid
flowchart LR
    A[A · platform] -- "AuthzPort / ModelConfigPort / RunPort" --> B[knowledge]
    A -- "同名端口" --> C[rag]
    A -- "ContentMaintenance" --> B
    B -- "ContentReader" --> C
    B -- "PageQualityPort / VisionPort" --> D[quality]
    C -- "ChatScopePort" --> A
    C -- "ModelProviderPort 探测" --> A
```

端口实现由 `app/container.py` 注入；域内只认 `contracts/ports.py` 的 Protocol。这样四域可以各自用 Fake 独立跑测试，联调时再替换真实实现。

---

## 3. 共享契约层清单（冻结区）

| 冻结区 | 位置 | 归属与变更规则 |
| --- | --- | --- |
| **契约 DTO / 枚举 / 错误 / 端口** | `src/pyknora/contracts/**`、`docs/contracts/**` | 四人共管。契约冻结阶段冻结为 `p0.1`；之后新增优先用可选字段，改名/改形状/改语义必须生产方 + 全部直接调用方评审，并同步更新 Fake、样例和 `tests/contract`。契约文档副本在 `docs/contracts/` |
| **共享基础设施** | `src/pyknora/shared/**` | A 管 `db/security/web`，D 管 `testing`；只放基础设施，禁止业务规则。变更需 A + D 复核 |
| **模块清单与边界说明** | `src/pyknora/*/MODULE.md` | 各域负责人维护；端口、任务、测试命令、依赖白名单的权威说明 |
| **数据库迁移链** | `migrations/**` | A 负责编号与合并；B/C 只提交本域表的迁移；跨域关系由双方复核 |
| **依赖与构建清单** | `pyproject.toml`、`uv.lock` | A 维护；新增依赖需说明所属域与用途，避免各域私自升级 |
| **工程配置** | `docker/**`、`.github/**`、`scripts/**` | A 管 Docker/Nginx，D 管 CI/评测，公共脚本由 A 统一维护 |
| **共享测试资产** | `test-fixtures/**`、`mocks/**` | D 维护；改动会影响所有域，PR 需通知 A/B/C |
| **契约回归与场景入口** | `integration-tests/contract/**`、`integration-tests/scenarios/**` | D 维护场景与门禁；场景涉及的两域负责人共同复核 |

**契约变更流程（建议写入 PR 模板）：**

1. 先在 `contracts/README.md` 记录变更提案与影响域；
2. 生产方提交契约与样例，调用方确认兼容；
3. 同步更新 `devtools/fakes`、`test-fixtures`、`integration-tests/contract`；
4. CI 的 `ci-contracts.yml` 通过后，其他域流水线才允许合并；
5. 破坏性变更提升契约版本，并在 `CHANGELOG.md` 留档。

---

## 4. 测试策略表

| 模块 | 单测入口（占位命令） | 依赖隔离方式 | 集成测试归属 | CI 流水线 |
| --- | --- | --- | --- | --- |
| `contracts` | `uv run pytest src/pyknora/contracts/tests` | 纯内存，无 DB/网络；固定 UUID 与时钟夹具 | `integration-tests/contract`（OpenAPI/SSE/任务载荷） | `ci-contracts.yml` |
| `shared` | `uv run pytest src/pyknora/shared` | 临时 schema / 临时目录；不装配任何领域 | 由使用方场景间接覆盖 | `ci-contracts.yml` |
| `platform`（A） | `make test-platform` → `pytest src/pyknora/platform` | `ModelProviderPort` 用 Fake；仓储用本域临时 schema；不启动 B/C/D | `s01`、`s06`、`s07` | `ci-platform.yml` |
| `knowledge`（B） | `make test-knowledge` → `pytest src/pyknora/knowledge` | `PageQualityPort/VisionPort/ModelProviderPort/IndexWritePort` 用 Fake；原件写临时目录；不启动 A/C/D | `s02`、`s03`、`s04`、`s08` | `ci-knowledge.yml` |
| `rag`（C） | `make test-rag` → `pytest src/pyknora/rag` | `ContentReader/AuthzPort/ModelConfigPort/RunPort` 用 Fake；检索用种子数据；不启动 A/B/D | `s05`、`s06` | `ci-rag.yml` |
| `quality`（D） | `make test-quality` → `pytest src/pyknora/quality` | 云 OCR/多模态由 `mocks/` HTTP 替身提供；无业务库 | `s03`、`s08` | `ci-quality.yml` |
| `app` | `uv run pytest src/pyknora/app/tests` | 容器注入全 Fake；不连真实云/DB 也可跑冒烟 | 所有场景的入口 | `ci-contracts.yml` |
| `worker` | `uv run pytest src/pyknora/worker/tests` | 内存队列 + Fake 端口；任务载荷契约校验 | `s02`、`s03`、`s08` | `ci-knowledge.yml` |
| `devtools` | `uv run pytest src/pyknora/devtools/tests` | 无外部依赖；校验 Fake 与 Protocol 一致 | 不直接对应场景 | `ci-contracts.yml` |
| 场景集成 | `make test-integration` → `pytest integration-tests/scenarios` | `docker compose -f docker/docker-compose.test.yml up -d` 拉起 pgvector/Nginx/mocks；API/Worker 以进程或容器启动 | 顶层独立目录，按场景组织 | `ci-integration.yml` |

**集成测试拉起方式：**

- **默认模式**：`docker/docker-compose.test.yml` 启动 `db`、`nginx`、`mocks`，API/Worker 以本地进程运行，外部模型全走 `mocks/`，结果可重复。
- **真实模式**：通过环境变量切换到 D-06 的授权测试端点，仅用于发布候选版本验收，不进入日常 CI。
- **契约模式**：`integration-tests/contract` 只校验 OpenAPI、SSE 事件顺序、`JobPayloadV1` 形状，不依赖真实云服务。

**模块测试运行方式建议：**

- `make test-platform` / `test-knowledge` / `test-rag` / `test-quality` 四个目标分别只跑对应目录。
- 每个模块 CI 只在自身目录或 `contracts` 变化时触发；`contracts` 变化时四个模块流水线全部触发。
- 模块单测不得 import 其他域包；用 import-linter 规则 + 测试目录隔离双重保证。

---

## 5. 并行开发建议

### 5.1 目录分配

| 成员 | 独占写入目录 | 共享但需评审 | 主要冲突对象 |
| --- | --- | --- | --- |
| **A · 平台** | `src/pyknora/platform/**`、`src/pyknora/app/**`、`src/pyknora/shared/db|security|web/**`、`docker/**`、`scripts/bootstrap|migrate|dev-api|dev-worker`、`migrations` 编号 | `contracts/**`、`pyproject.toml`、`.env.example` | `app/container.py`、`app/routers.py`、`migrations/versions` |
| **B · 入库** | `src/pyknora/knowledge/**`、`src/pyknora/worker/tasks.py`、本域迁移 | `contracts/knowledge.py`、`test-fixtures/documents|migration`、`mocks/ocr` | `worker` 注册、`migrations`、`ingestion` 与 D 的质量接口 |
| **C · 问答** | `src/pyknora/rag/**`、本域迁移、`docs/api/sse.md` | `contracts/qa.py`、`contracts/sse.py`、`test-fixtures/eval`、`mocks/deepseek|embeddings|rerank` | `app/container.py`、`contracts` 的检索/证据 DTO |
| **D · 质量与门禁** | `src/pyknora/quality/**`、`src/pyknora/devtools/**`、`test-fixtures/**`、`mocks/**`、`integration-tests/**`、`.github/workflows/**` | `contracts/quality.py`、`shared/testing/**`、`docs/adr` | 所有共享测试资产、CI 门禁、`docker-compose.test.yml` |

### 5.2 冲突点与规避

| 冲突点 | 风险 | 规避方式 |
| --- | --- | --- |
| `contracts/**` | 四人同时改 DTO，反复返工 | 契约冻结阶段冻结 `p0.1`；之后每次变更走「生产方 + 调用方」双评审；破坏性变更升版本；CI 契约回归作为合并门禁 |
| `app/container.py`、`app/routers.py`、`worker/tasks.py` | 装配文件成为多人热文件 | 每个域暴露 `register(container)` / `router`；中央文件只在契约冻结阶段与集成节点动；CODEOWNERS 指定 A/D 合并 |
| `migrations/versions/` | 迁移编号冲突、链分叉 | 预分配号段：A `0001–0099`，B `0100–0199`，C `0200–0299`；A 在每个阶段末合并一次；迁移 PR 必须空库 + 旧数据各跑一次 |
| `shared/**` | 被当成第二个 `utils/` | 只允许无业务的基础设施；A/D 双人复核；领域特有逻辑必须留在本域 |
| `test-fixtures/**`、`mocks/**` | 一处改动影响所有域 | D 统一维护并版本化；变更在团队频道公告；场景测试锁定数据版本 |
| `pyproject.toml` / `uv.lock` | 各人私自加依赖、版本漂移 | A 统一维护；新增依赖在 PR 中注明域与用途；CI 使用锁文件 |
| `docker/docker-compose.test.yml` | 集成环境不一致 | A 维护运行依赖，D 维护 mock 服务；集成测试只认该 compose |
| 跨域数据库外键 | 单模块测试被迫建全库 | 跨域只存 ID，通过端口校验归属；同一域内保留外键；该决策写入 `docs/adr/0003-db-ownership.md` |

### 5.3 分支与交付节奏

- **主干 + 短分支**：`feat/A-02-tenant-authz`、`feat/B-04-ingest-pipeline`、`feat/C-04-langgraph-qa`、`feat/D-03-quality-rules`；分支在单个阶段内完成并合并。
- **阶段 1**：四人共同冻结 `contracts/`、`devtools/fakes`、`devtools/seeds`、`test-fixtures/tenants`；产出契约版本 `p0.1` 和统一 Mock。
- **阶段 2**：各域只跑本域单测；跨域依赖全用 Fake；每个阶段一次接口对齐会。
- **阶段 3–4**：按场景逐个把 Fake 替换为真实实现；`integration-tests/scenarios` 逐场景点亮。
- **阶段 5**：D-07 在同一候选版本汇总七项门槛；A/B/C 提交本域复验证据。

### 5.4 构建产物与依赖清单

- **单一可部署单元**：本项目是模块化单体，不为每个域拆独立 `pyproject.toml`，避免版本漂移和装配复杂化。依赖与构建清单统一在根 `pyproject.toml` + `uv.lock`；构建产物在根 `dist/`。
- **每个域用 `MODULE.md` 作为模块清单**：声明本域允许依赖的第三方库、提供的端口、测试命令、复核人。新增第三方依赖必须同步更新该文件。
- **镜像产物**：`docker/Dockerfile.api` 与 `docker/Dockerfile.worker` 共用同一 wheel，只换启动命令；版本标签与提交号绑定。
- 若未来某域需要独立部署，再把该域提升为 `packages/<name>/pyproject.toml` 的 uv workspace 包；P0 不提前拆。

---

## 6. 输出前自检

- [x] 所有功能切片都有独立 `tests/`，且不依赖其他域的 import。
- [x] 四域之间无 import 边，依赖方向为 `app/worker → 域 → contracts/shared`，无环。
- [x] `contracts/`、`shared/`、`migrations/`、共享测试资产均标记为冻结/半冻结区，并给出变更流程。
- [x] `integration-tests/` 独立于模块单测，按场景而非模块组织。
- [x] 每个模块都给出测试运行命令占位（`make test-<域>` 或 `pytest <模块目录>`）。
- [x] 按业务域/功能切片垂直切分，未使用全局 `utils/`、`handlers/` 等技术层目录。
- [x] 提供 `test-fixtures/`、`mocks/`、`docker-compose.test.yml` 的独立占位。
- [x] CI 按模块拆分流水线，`contracts` 变化可触发全模块回归。

---

## 7. P0 功能、任务与目录对照

> 依据 PRD v1.5（`FR-001`~`FR-008`、`US-01`~`US-10`、`AC-*`）与 `docs/architecture/overview.md`。
> 任务号沿用 `A-01`…`D-07`；每项任务的功能点、接口、文件落点与验收证据见团队资料目录《PyKnora_P0_任务拆解与四人开发指南.md》。

| 需求 | 用户可感知能力 | 模块 | 目录 | 负责人 | 任务 | 场景 |
| --- | --- | --- | --- | --- | --- | --- |
| FR-001 | 登录、工作区隔离、三角色 | M1 | `platform/identity`、`platform/tenancy` | A（C 协作） | `A-02`、`A-07` | s01 |
| FR-002 | 工作区独立配置聊天/向量/重排模型 | M2 | `platform/model_config`、`rag/providers` | A + C | `A-03`、`A-05`、`C-02` | s07 |
| FR-003 | 知识库与文档管理、覆盖更新 | M3 | `knowledge/catalog`、`knowledge/documents` | B | `B-02`、`B-04`、`B-05` | s02 |
| FR-004 | 五格式上传、OCR、状态与重试 | M4 | `knowledge/ingestion`、`quality/vision`、`quality/review` | B + D | `B-03`、`B-04`、`D-02`、`D-03` | s02、s03 |
| FR-005 | 单 URL 导入与来源归档 | M4 | `knowledge/url_import` | B | `B-06` | s04 |
| FR-006 | 混合检索、过滤与来源定位 | M5 | `rag/retrieval` | C | `C-03` | s05 |
| FR-007 | 多轮流式问答、拒答、引用 | M6 | `rag/qa`、`rag/citations` | C | `C-04`、`C-05` | s05、s06 |
| FR-008 | 执行上限、取消、运行记录与审计 | M7 | `platform/runtime_control` | A（C 协作） | `A-04`、`C-06` | s06 |
| 专项 | OCR 降级与二次审核 | M4 | `quality/vision`、`quality/review` | D（B 接入） | `D-02`~`D-04` | s03 |
| 专项 | WeKnora 存量迁移 | M8 | `knowledge/migration` | B | `B-07` | s08 |
| 专项 | 离线评测与上线门禁 | M8 | `quality/evaluation` | D | `D-05`、`D-07` | s08 |

**任务 → 主要目录（速查）：**

| 任务 | 主要目录/文件 |
| --- | --- |
| `A-01` | `app/`、`shared/db/`、`contracts/`、`docker/`、`scripts/` |
| `A-02` | `platform/identity/`、`platform/tenancy/`、`platform/adapters/authz.py` |
| `A-03` | `platform/model_config/`、`platform/adapters/model_config.py` |
| `A-04` | `platform/runtime_control/`、`platform/adapters/run.py` |
| `A-05` | `platform/tests/`、`integration-tests/scenarios/s07_*` |
| `A-06` | `docker/`、`scripts/`、`nginx/` |
| `A-07` | `platform/tests/`、`integration-tests/scenarios/s01_*`、`s06_*` |
| `A-08` | `docker/`、`dist/`（证据） |
| `B-01` | `contracts/knowledge.py`、`contracts/quality.py`、`test-fixtures/` |
| `B-02` | `knowledge/catalog/`、`knowledge/documents/`、`shared/storage/` |
| `B-03` | `knowledge/ingestion/parsers/`、`knowledge/ingestion/ocr/` |
| `B-04` | `knowledge/ingestion/{pipeline,publisher,worker_tasks}.py` |
| `B-05` | `knowledge/documents/service.py`、`knowledge/catalog/service.py` |
| `B-06` | `knowledge/url_import/` |
| `B-07` | `knowledge/migration/` |
| `B-08` | `test-fixtures/`、`integration-tests/scenarios/` |
| `C-01` | `contracts/qa.py`、`contracts/sse.py`、`devtools/seeds/chat.py` |
| `C-02` | `rag/providers/`、`rag/adapters/model_provider.py` |
| `C-03` | `rag/retrieval/`、`rag/adapters/{retrieval,index_write}.py` |
| `C-04` | `rag/qa/`、`rag/adapters/chat_scope.py` |
| `C-05` | `rag/citations/` |
| `C-06` | `rag/tests/`、`integration-tests/scenarios/{s05,s06}_*` |
| `C-07` | `dist/`（报告） |
| `D-01` | `.github/`、`integration-tests/`、`devtools/`、`mocks/` |
| `D-02` | `quality/vision/` |
| `D-03` | `quality/review/` |
| `D-04` | `quality/tests/`、`test-fixtures/documents/`、`mocks/{ocr,vision}/` |
| `D-05` | `quality/evaluation/`、`scripts/eval.ps1` |
| `D-06` | `integration-tests/scenarios/` |
| `D-07` | `dist/eval/`、`.github/workflows/ci-release.yml` |
