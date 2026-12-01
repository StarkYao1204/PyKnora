# model_config · 模型配置、探测与启用

> 所属：A 域 platform · 负责人 A · 依据 01 §2.2、02 §2.2–§2.3

## 1. 职责

- 三类模型配置的版本化管理：`CHAT` / `EMBEDDING` / `RERANK`。
- API Key 按工作区与用途独立加密落库、掩码展示，只向对应适配器解密。
- 真实探测：`CHAT` 验证流式响应、`EMBEDDING` 校验维度、`RERANK` 校验候选标识与有限评分。
- 启用：`DRAFT → ACTIVE`（探测通过且指纹匹配），旧的置 `RETIRED`；同租户同用途仅一个 `ACTIVE`。
- 已有向量数据时，新 Embedding 配置先保存，经 `EmbeddingMigrationPlan` 受控迁移后再切换。

**不做：** 模型调用本身（C）。

## 2. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `W/model-configs` | `ModelConfigSlotsView`，只含已生效的三类配置 |
| GET/POST | `W/model-configs/{model_type}/versions` | 列表 / `ModelConfigInput{provider,endpoint,model_name,api_key,timeout_ms}` → 201 新草稿 |
| GET/DELETE | `.../versions/{model_config_id}` | 详情 / 撤销（引用中或生效中不可撤销） |
| POST | `.../probe` | `ProbeResult{ok,latency_ms,checked_at,embedding_dimension?,failure?}` |
| POST | `.../activation` | `ModelConfigView`；未探测或指纹不匹配 → `409 MODEL_PROBE_REQUIRED` |

约定：

- `ModelConfigView` 只返回 `api_key_masked`；明文/密文永不回显。
- 修改配置 = 新建版本；`config_version` 递增。
- 探测绑定当前参数指纹；任何关键参数变化需新版本 + 新探测。
- 已有向量时，激活前必须走迁移计划，否则 `409 MODEL_MIGRATION_REQUIRED`。

## 3. 依赖

- 表：`model_configs`（`(workspace_id, model_type, config_version)` 唯一）。
- 共享：`shared/security/envelope.py`（AES-GCM + `key_version`，主密钥只读挂载）。
- 契约：`contracts/model_config.py`（`ModelConfigInput/View`、`ProbeResult`、`ModelRuntime`、`EmbeddingMigrationPlan`）。
- 端口：`ModelProviderPort.probe`（C）。

## 4. 技术栈

- FastAPI + SQLAlchemy 2.x async；Pydantic v2。
- 信封加密；密文列带密钥版本；运行配置 `ModelRuntime` 为短生命周期对象，禁止序列化。
- 测试：pytest + Fake `ModelProviderPort`（成功/超时/鉴权/维度/评分异常）。

## 5. 单元测试

```powershell
uv run pytest src/pyknora/platform/model_config/tests
```

- `test_config_versions.py`：版本创建、掩码、密文、`DRAFT/ACTIVE/RETIRED`、密钥版本轮换。
- `test_probe_activation.py`：失败不可启用、指纹不匹配、同用途唯一 `ACTIVE`、双租户隔离、维度与评分校验。

## 6. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| 阶段 2 | 版本、密文、掩码 |
| 阶段 2 | 三类探测与指纹 |
| 阶段 2 | 启用规则与唯一性；Embedding 迁移计划 |
| 阶段 3 起 | s07 |

## 7. 验收标准

- s07：双租户各自探测互不干扰，配置不可交叉访问。
- 数据库、日志、响应均无明文密钥。
- 未探测/探测失败不可启用；启用后修改必须新版本。
- 新 Embedding 配置在迁移完成前不替换线上向量口径。
