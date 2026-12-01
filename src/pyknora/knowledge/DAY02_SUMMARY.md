# PyKnora · Day02 小结（B 模块 · 负责人 B）

> 日期：2026-12-01
> 分支：`li`（个人工作支线，本地领先 `origin/li` **6 个提交**，均未 push）
> 范围：精简方案《PyKnora_精简范围_知识库与索引_四人协作计划》中 B 的 5 个任务 S-B1 ~ S-B5

---

## 一、今日完成情况

精简方案中 B 模块的全部 5 个任务 **S-B1 ~ S-B5 已完成**，均为 dataclass 先行、可运行、可自测，且未 push（继续攒着统一推送）。

| 任务 | 阶段 | 内容 | commit | 自测 |
| --- | --- | --- | --- | --- |
| S-B1 | P0 | 冻结 B 域 DTO 与枚举（dataclass 先行） | `48f2022` | ✅ |
| S-B2 | P1–P2 | 文档与版本（状态机 + 同名覆盖，内存 Fake） | `ac1608e` | ✅ 7 测试 |
| S-B3 | P2 | 来源归档（source_archive 登记与查询，内存 Fake） | `e01bc65` + `b14158d`（补充校验） | ✅ 9 测试 |
| S-B4 | P2 | 最小解析与切片（TXT/MD 确定性 chunk，稳定键） | `40f934a` | ✅ 8 测试 |
| S-B5 | P3 | 双索引发布协调器（Fake IndexWritePort 先行） | `ce867ba` | ✅ 5 测试 |

**合计 29 个单元测试全部通过**，契约 dataclass/枚举可正常导入。

---

## 二、各任务产出与落点

### S-B1 · 契约冻结
- `contracts/enums.py`：`SourceType`、`VersionStatus`、`JobStatus`、`JobType`、`BatchOutcome`
- `contracts/common.py`：`VersionRef`、`SourceRef`、`SourceLocator`、`SourceExcerpt`、`AttemptRef`、`JobPayloadV1`、`ActiveScope`
- `contracts/knowledge.py`：`KbInput/KbPatch/KbView`、`DocumentView/DocumentVersion/SourceArchiveView/DocumentChunk`、`IngestionJobView/DeletionJobView/UploadAccepted/BatchDocumentsInput/BatchResult*`
- `contracts/ports.py`：仅 B 是生产者的 `ContentReader` 端口签名
- `devtools/seeds/documents.py`：TXT/MD 确定性种子
- `contracts/tests/`：`test_enums.py`、`test_dto_shapes.py`

### S-B2 · 文档与版本
- `knowledge/documents/{models,repository,service,api}.py` + `tests/test_document_lifecycle.py`
- 核心：状态机（QUEUED→PARSING→READY/FAILED，终态不回退）、同名覆盖生成新版本、跨租户隔离、`DocumentRepository` Protocol + 内存实现

### S-B3 · 来源归档
- `knowledge/documents/` 内追加 `SourceArchive` 模型 + `SourceArchiveRepository` + `SourceArchiveService` + `SourceArchiveApi`
- 核心：**强绑定 `version_id`**（每版本一条归档）、按版本查询、租户隔离、`validate_version` 可选校验（自测开启/API 默认关闭）

### S-B4 · 最小解析与切片
- `ingestion/parsers/detect.py`（TXT/MD 类型检测）、`ingestion/parsers/text.py`（带行号锚点解析）、`ingestion/chunker.py`（切片器）、`ingestion/tests/test_chunker.py`
- 核心：**确定性切片**——`chunk_id = "chunk-{version_id}-{ordinal}"`（无随机 uuid），同版本同输入重试任意次结果完全一致；TXT 每 20 行 + 空行分段，MD 空行分段

### S-B5 · 双索引发布
- `ingestion/publisher.py`（发布协调器）、`ingestion/tests/fake_index_port.py`（Fake IndexWritePort）、`ingestion/tests/test_publisher.py`
- 核心：先写双索引成功后才切换 `active_version_id`，任一索引失败抛错、不切换、旧版保留

---

## 三、关键边界遵守情况

- ✅ 只写 B 域目录，未碰 A/C/D 域、`pyproject.toml`/`uv.lock`、`migrations/`
- ✅ 未定义/修改 C 的 `IndexWritePort` 契约（真实端口由 C 冻结，B 只在 `publisher.py` 内定义消费侧 Protocol）
- ✅ 严格对齐已冻结契约（方案甲：S-B3 未新增 URL/许可字段）
- ✅ 全部 dataclass 先行，预留「转 Pydantic 校验」注释
- ✅ 全程未 commit 到 main；6 个提交均只在本地 li，未 push

---

## 四、待跟进台账（非阻塞）

1. **LF/CRLF 换行警告**：提交时多次出现，属仓库底座问题（`.gitattributes` 未统一换行），应由底座（A-01/D-01）统一修复。
2. **api 穿透私有属性**：`DocumentApi` 通过 `self._service._repo` 访问私有属性，后续接 DB 前在 service 增加公开查询方法。
3. **来源归档版本校验**：已支持可选 `validate_version` 开关，后续接 DB 由外键约束兜底。

> 详见 `src/pyknora/knowledge/documents/README.md` §4.2 / §4.3。

---

## 五、需要同步/协调的事项

1. **向 A-01**：`pyproject.toml` 依赖为空（连 `pytest`、`pydantic` 都未装），目前自测用 `uv run python xxx.py` 直接运行 + 手写断言替代。后续需要 A-01 补依赖后，契约测试（`contracts/tests/`）才能真正用 pytest 跑。
2. **向 C**：S-B5 用 Fake `IndexWritePort` 独立开发，等 C 冻结真实 `IndexWritePort` 契约后，`Publisher` 按同一方法签名切换对接即可，B 发布逻辑无需改动。
3. **推送**：6 个提交待你确认后统一 `git push origin li`（只推 li，不影响 main）。
