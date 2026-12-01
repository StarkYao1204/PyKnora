# mocks · 外部服务 HTTP 替身

> 归属：D 维护；与真实端口**同构**：相同路径、响应结构、错误码口径。
> 用途：单测与集成测试的可重复外部依赖；不模拟未定义行为。

## 1. 服务清单

| 目录 | 模拟对象 | 必须覆盖 |
| --- | --- | --- |
| `deepseek/` | 聊天补全（流式，`ChatDeepSeek` 兼容） | 正常分片、超时、限流、鉴权失败、中途断开、取消 |
| `embeddings/` | 云 Embedding | 正常批量、维度不符、批量顺序、空输入 |
| `rerank/` | 云 Rerank | 正常评分、候选缺失、评分越界/非有限、异常载荷 |
| `ocr/` | 云 OCR | 直通、低质、失败、空白页、页码映射 |
| `vision/` | 云多模态 | 成功、失败、复核不通过、超时 |

## 2. 约定

- 响应结构与 `contracts/*.py` 对应 DTO 一致；错误使用 `01` 的错误码（`RATE_LIMITED`、`UPSTREAM_TIMEOUT` 等）。
- 支持按请求头/参数选择场景（如 `X-Mock-Scenario: timeout`）。
- 记录脱敏请求日志，供断言“是否调用、调用几次”。
- 不返回随机内容；变化由场景参数指定。
- OCR/Vision 只接收单页图像，用于验证出站最小化。
- Embedding 返回 `EmbeddingBatch{model_config_id,dimension,vectors}`；Rerank 返回带 `chunk_id/rank` 的候选。

## 3. 启动

```powershell
docker compose -f docker/docker-compose.test.yml up -d mocks
```

## 4. 验收标准

- 每个 mock 至少“成功 + 一种失败”。
- 字段变更必须与 `contracts` 同步。
- mock 模式下集成测试结果可重复。
