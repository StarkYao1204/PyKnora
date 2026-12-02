# s07 · 模型配置探测隔离

> 主要域：A（配置）+ C（探测） · 复核：A、C

## 目标

验证双租户三类配置隔离、探测与启用规则、凭据保护、Embedding 受控迁移。

## 前置

- 双租户各自创建 `CHAT` / `EMBEDDING` / `RERANK` 配置。
- `mocks/` 支持成功、超时、鉴权失败、维度不符、评分越界。

## 步骤

1. 各自 `POST W/model-configs/{model_type}/versions` 创建草稿并 `probe`。
2. 交叉访问对方配置。
3. 构造探测失败，尝试 `activation`。
4. 构造指纹不匹配，尝试 `activation`。
5. 对已有向量的租户，保存新 Embedding 配置并尝试直接启用。
6. 检查数据库、日志、响应中的密钥表现。

## 验收编号

| 编号 | 验收点 |
| --- | --- |
| S07-1 | 配置按 `(workspace_id, model_type)` 隔离；交叉访问 403/404 |
| S07-2 | 三类探测分别校验：聊天流、Embedding 维度、Rerank 候选 ID 与有限评分 |
| S07-3 | 失败草稿不可启用（`409 MODEL_PROBE_REQUIRED`）；指纹不匹配拒绝 |
| S07-4 | 同租户同用途仅一个 `ACTIVE`，其余 `DRAFT/RETIRED` |
| S07-5 | 已有向量时未走迁移计划 → `409 MODEL_MIGRATION_REQUIRED` |
| S07-6 | 响应仅 `api_key_masked`；库内为密文；日志无明文密钥 |

## 运行

```powershell
uv run pytest integration-tests/scenarios/s07_model_config_probe
```
