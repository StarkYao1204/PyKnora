# mocks · 外部服务 HTTP 替身

> 归属：D 维护；与真实端口**同构**：相同路径、相同响应结构、相同错误码。
> 用途：单测与集成测试的可重复外部依赖；不模拟未定义行为。

## 1. 服务清单

| 目录 | 模拟对象 | 必须覆盖的行为 |
| --- | --- | --- |
| `deepseek/` | 聊天补全（流式，LangChain `ChatDeepSeek` 兼容） | 正常分片、超时、限流 429、鉴权 401、中途断开、取消 |
| `embeddings/` | 云 Embedding | 正常批量、维度不符、批量顺序、空输入 |
| `rerank/` | 云 Rerank | 正常评分、候选缺失、评分越界、异常载荷 |
| `ocr/` | 云 OCR | 直通、低质、失败、空白页、页码映射 |
| `vision/` | 云多模态 | 成功、失败、复核不通过、超时 |

## 2. 约定

- 响应结构与 `contracts/*.py` 中对应 DTO 一致；错误使用真实服务的状态码与字段。
- 支持按请求头/查询参数选择"场景"（如 `X-Mock-Scenario: timeout`），同一服务覆盖多路径。
- 所有 mock 记录请求日志（脱敏），用于断言"是否被调用、调用几次"。
- 不返回随机内容；变化由场景参数显式指定。
- OCR/Vision 替身只接收单页图像，用于验证出站最小化。

## 3. 启动

由 `docker/docker-compose.test.yml` 统一拉起，端口映射固定；单测可另起进程内替身。

```powershell
docker compose -f docker/docker-compose.test.yml up -d mocks
```

## 4. 验收标准

- 每个 mock 至少有"成功 + 一种失败"两条路径。
- 与真实端口同构的字段变更必须与 `contracts` 同步。
- 集成测试在 mock 模式下结果可重复。
