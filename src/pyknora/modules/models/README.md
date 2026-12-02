# models · M2 模型配置与推理网关

> 对应系统架构 M2 / PRD FR-002（工作区独立配置聊天、向量及重排模型）。

## 职责

- **config/**：模型配置 CRUD、版本、探测、启用（model_configs 表）；
  API Key 信封加密落库、掩码展示。
- **providers/**：推理适配（Embedding 已实现；聊天 / Rerank 待实现）。
- **adapters/model_config.py**：`ModelConfigPort` 实现（get_runtime，短生命周期运行凭据）。

## 对外

- 契约：`contracts/models.py`（ModelConfig* / ProbeResult / ModelRuntime /
  EmbeddingMigrationPlan / EmbeddingBatch、ModelConfigPort / ModelProviderPort）。
- 路由：`/workspaces/{workspace_id}/model-configs*`（versions / probe / activation）。
- 探测调用推理适配端口；`EmbeddingMigrationPlan` 用于换配置时的受控迁移（配合 retrieval）。

## 测试

```powershell
uv run pytest src/pyknora/modules/models
```
