# models · 模型配置与推理适配

## 职责

**config/** 模型配置

- 配置按用途（`CHAT` / `EMBEDDING` / `RERANK` / `VISION`）分版本管理（`model_configs`）：新建即草稿，探测成功后才能启用，同一用途同时只有一个生效。
- 启用规则：Embedding 在知识库已有索引时不允许直接换配置（409 `MODEL_MIGRATION_REQUIRED`），必须走重建；Chat 可由管理员切换为工作区默认。
- 探测（`probe.py`）：对兼容接口发一次最小请求，检查状态码与响应结构；Embedding 会得到向量维度。超时、429 / 5xx 归为可重试，其余 4xx 归为请求问题。
- 密钥（`crypto.py`）：API Key 经信封加密落库，对外只返回掩码。

**adapters/model_config.py** `ModelConfigPort` 实现

- `get_runtime`：优先取库里的生效配置，没有则回落环境变量；带迁移计划时返回目标配置（不要求它已启用）。
- `switch_active`：在调用方事务内退役旧配置、启用目标配置，供代次激活 / 回滚使用。

**providers/** 调用适配

| 文件 | 说明 |
| --- | --- |
| `chat.py` | 经 LangChain 的 `init_chat_model` 初始化任意 OpenAI 兼容 Chat 模型；`provider=mock` 为离线替身；支持同步与流式 |
| `embeddings.py` | `mock` 或 OpenAI 兼容接口；按条数（10）与字符预算（6000）分批，保持返回顺序 |
| `rerank.py` | `mock`、DashScope 兼容接口（`/reranks`）及其它兼容接口（`/rerank`）；未配置时返回 `None`，由检索层降级 |
| `recognition.py` | 多模态：把图片转成 data URL 发给 OpenAI 兼容的 Chat 接口；未配置时抛 `RecognitionUnavailable` |

上游返回 429 / 5xx 或超时一律抛 `retryable=True` 的 `DomainError`，后台任务据此自动重试；上游的错误体只进日志，不进给用户的文案。OCR 不在本模块（本地 RapidOCR，见 ingestion）。

## 对外

- 类型与端口：`contracts/models.py`。
- 路由（`/api/v1/workspaces/{w}/model-configs`，除特别说明外均需管理员）：

| 路径 | 说明 |
| --- | --- |
| `GET ""`、`GET /effective` | 各用途当前生效的配置 / 实际生效配置及来源 |
| `GET /readiness`（登录即可） | Chat、Embedding、Rerank 是否可用 |
| `GET`、`POST /{model_type}/versions` | 列出 / 新建配置版本 |
| `GET`、`DELETE /{model_type}/versions/{model_config_id}` | 查看 / 删除 |
| `POST .../versions/{model_config_id}/probe`、`POST .../versions/{model_config_id}/activation` | 探测 / 启用 |
| `GET /CHAT/options`（登录即可）、`POST /CHAT/switch/{model_config_id}` | 可选 Chat 模型 / 切换工作区模型 |
| `POST /EMBEDDING/{model_config_id}/switch` | `{kb_id, settings?}`：对指定知识库发起全量重建并切换 Embedding |

换 Embedding 配置的迁移与重建由 retrieval 执行，本模块只提供目标配置的运行凭据与同事务切换。

## 测试

```powershell
uv run pytest src/pyknora/modules/models
```
