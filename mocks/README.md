# mocks · 外部服务 HTTP 替身

给集成测试提供可重复的外部依赖，不访问真实网络。只用于开发与测试，生产环境禁止加载。

## 1. 现状

| 目录 | 模拟对象 | 状态 |
| --- | --- | --- |
| `embeddings/` | OpenAI 兼容的 Embedding 服务 | 已实现 |
| `deepseek/` | 聊天补全 | 预留，未实现 |
| `ocr/` | 云 OCR | 预留，未实现 |
| `rerank/` | 云 Rerank | 预留，未实现 |
| `vision/` | 云多模态 | 预留，未实现 |

OCR 在系统里由本地 RapidOCR 承担，Chat / Rerank / Vision 在测试中用进程内的离线替身（`provider=mock`），因此后四个目录目前没有内容。

## 2. Embedding 替身

实现在 `src/pyknora/devtools/mocks/embeddings.py`，本目录的 `embeddings/app.py` 是独立进程的启动入口。向量由文本与配置 ID 确定性生成，同样的输入永远得到同样的向量。

| 接口 | 说明 |
| --- | --- |
| `GET /health` | 存活检查 |
| `POST /v1/probe` | 模拟连通性探测，返回向量维度 |
| `POST /v1/embeddings` | 模拟批量向量化，按输入顺序返回 |
| `GET /admin/stats` | 调用次数与最近事件，供断言「是否调用、调用几次」 |
| `POST /admin/reset` | 清空计数 |

用请求头 `X-Mock-Scenario` 选择场景，默认 `ok`；可选 `auth_failed`、`timeout`、`rate_limited`、`empty_input`、`dim_mismatch`（配合 `X-Mock-Target-Dim` 指定不一致的维度）。响应结构与错误码口径和真实接口一致。

## 3. 使用方式

集成测试在进程内直接创建应用并挂到一个空闲端口，不需要单独启动：

```python
from pyknora.devtools.mocks.embeddings import create_mock_embeddings_app
app = create_mock_embeddings_app(default_dim=8)
```

`s02`、`s04`、`s05`、`s06`、`s07` 的真实 PostgreSQL 场景都这样使用它。需要独立进程时：

```powershell
uv run uvicorn mocks.embeddings.app:app --port 8001
```

没有为 mocks 提供 compose 服务。
