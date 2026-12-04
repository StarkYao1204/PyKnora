# models · M2 模型配置与推理适配

## 职责

- **config/**：模型配置版本、探测、启用（`model_configs`）；API Key 信封加密落库、
  掩码展示；同用途仅一个 ACTIVE。
- **providers/**：Chat（含 mock 与流式）、Embedding、Rerank、多模态 Vision 适配；
  OCR 不在此模块（本地 RapidOCR，见 ingestion）。
- **adapters/model_config.py**：`ModelConfigPort` 实现：
  `get_runtime`（含迁移计划时取目标配置）与 `switch_active`（激活/回滚同事务切换）。
- 识别模型：`VISION` 可作为模型配置或环境变量兜底；OCR 由 `OCR_BACKEND` 控制。

## 对外

- 契约：`contracts/models.py`（`ModelConfig*` / `ProbeResult` / `ModelRuntime` /
  `EmbeddingMigrationPlan` / `EmbeddingBatch`、`ModelConfigPort` / `ModelProviderPort`）。
- 路由：`/workspaces/{w}/model-configs`（slots / versions / probe / activation /
  readiness / CHAT options 与 switch）。
- 换 Embedding 配置的迁移由 retrieval 发起，本模块提供目标运行凭据与同事务切换。

## 测试

```powershell
uv run --frozen pytest src/pyknora/modules/models
```
