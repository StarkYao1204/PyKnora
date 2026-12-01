# 数据归属与跨域读写边界

> 依据 `docs/architecture/overview.md` §6.3、§8、§9。

## 1. 原则

1. **单库多域**：所有表在同一 PostgreSQL，按域划分归属；`Workspace.id` 是租户隔离键。
2. **一个表只有一个写方**：跨域只能通过端口读取或请求写入。
3. **跨域只存 ID**：不建跨域外键；归属由 `workspace_id` + 父级资源标识校验。
4. **同域内保留外键**；文档版本、切片与索引均受 `workspace_id` 约束。
5. **迁移分段**：A `0001–0099`，B `0100–0199`，C `0200–0299`。

## 2. 核心实体与表

| 域 | 实体 / 表 | 关键约束 | 说明 |
| --- | --- | --- | --- |
| A | `USER` / `users` | 用户名唯一 | 内置账号，加盐哈希 |
| A | `AUTH_SESSION` / `auth_sessions` | 会话令牌只存哈希 | 服务端会话，登出即失效 |
| A | `WORKSPACE` / `workspaces` | `id` 为租户隔离键 | 工作区即租户 |
| A | `WORKSPACE_MEMBER` / `workspace_members` | `(workspace_id, user_id)` 唯一 | 记录本租户角色 |
| A | `KB_ACCESS` / `kb_access` | `(workspace_id, knowledge_base_id, user_id)` 唯一 | 知识库级授权 |
| A | `WORKSPACE_MODEL_CONFIG` / `workspace_model_configs` | `(workspace_id, model_type, version)` | 加密凭据 + 探测结果 |
| A | `runs` | `request_id` 唯一；终态条件更新 | 运行状态：`RUNNING` → 四终态 |
| A | `EXECUTION_AUDIT` / `execution_audits` | 字段白名单 | 脱敏审计 |
| B | `KNOWLEDGE_BASE` / `knowledge_bases` | `(workspace_id, name)` 唯一 | |
| B | `DOCUMENT` / `documents` | `active_version_id` 指向发布版本 | 用户可见状态四态 |
| B | `DOCUMENT_VERSION` / `document_versions` | `(document_id, version)` 唯一 | 发布/失效状态、内容哈希 |
| B | `SOURCE_ARCHIVE` / `source_archives` | 一版一条 | 文件/网页来源归档 |
| B | `DOCUMENT_CHUNK` / `document_chunks` | `(version_id, ordinal)` 唯一 | 片段序号 + 定位信息 |
| B | `INGESTION_JOB` / `ingestion_jobs` | `(version_id, attempt_id)` 唯一 | 尝试、识别路径、错误分类 |
| B | `url_imports` | `(kb_id, normalized_url)` 唯一 | 确认与许可留痕 |
| C | `CHAT_SESSION` / `chat_sessions` | 归属 workspace + user | |
| C | `CHAT_MESSAGE` / `chat_messages` | `(session_id, seq)` | 消息与终态 |
| C | `CITATION_BINDING` / `citation_bindings` | `(message_id, ordinal)` 唯一 | 角标 → 文档/版本/切片 |
| C | 向量表 / 关键词索引 | 含 `workspace_id`、`version_id`、`embedding_config_id`、维度 | pgvector + `tsvector`/GIN |

## 3. 跨域读写矩阵

| 场景 | 读方 | 写方 | 通道 |
| --- | --- | --- | --- |
| 鉴权判定 | B、C | A | `AuthzPort` → `AuthorizedScope` |
| 取模型配置 | B、C | A | `ModelConfigPort`（只返回运行时配置） |
| 记录运行/终态/审计 | C | A | `RunPort` |
| 读取已发布内容 | C | B | `ContentReader` |
| 覆盖/删除后内容维护 | A | B | `ContentMaintenance` |
| 入库任务投递 | A、B | B | `IngestTaskPort`（同事务入队） |
| 页级质量决策 | B | D | `PageQualityPort` |
| 页图转录 | B | D | `VisionPort` |
| 会话范围校验 | A | C | `ChatScopePort` |
| 模型探测 | A | C | `ModelProviderPort` |
| 索引写入 | B | C | `IndexWritePort` |

## 4. 一致性与可见性规则

- **发布**：只有向量与关键词索引都确认就绪，发布事务才提交并切换 `active_version_id`；旧版自切换起不可检索、不可预览。
- **覆盖失败**：保留旧版继续服务，新版失败原因可见。
- **删除**：非空知识库删除需二次确认；确认后立即停止列表/检索/预览/下载并挡住在途发布；级联清除原件、记录、切片与索引后才报完成，删除任务可重试。
- **重试**：取得版本执行权后清理未发布中间数据；切片按 `(version_id, ordinal)` 幂等写入。
- **向量一致性**：向量记录保存 `embedding_config_id` 与维度；查询与候选使用同一有效配置。新 Embedding 配置先保存为待启用，由运维完成受控迁移后切换。
- **引用失效**：撤权、删除、覆盖后，引用预览返回拒绝；绑定保留最小标识供状态判断。

## 5. 原文定位

| 层级 | 必需信息 |
| --- | --- |
| 回答引用 | 消息 ID、角标、文档 ID、版本 ID、切片 ID |
| 切片位置 | 片段序号、页码范围、章节路径、原文偏移或稳定锚点、识别来源 |
| 页面质量记录 | 租户、版本、尝试、页码、识别路径、阈值版本、初检/复核结论、原因类别 |
| 文档版本 | 来源归档、内容哈希、发布及失效状态 |
| 原始来源 | 文件名、存储标识、哈希；网页另有标题、原始/最终 URL、抓取时间、确认及许可记录 |

PDF 保持原始页码（含 OCR/多模态页）；DOCX、MD、HTML 用标题路径；TXT 用段落或行号。
