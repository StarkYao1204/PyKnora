# devtools · 开发与测试支撑（禁止进入生产）

> 归属：D 域 · 负责人 D
> 使用范围：单元测试、本地开发、契约一致性校验。**生产启动必须拒绝加载本包。**

## 1. 内容

| 目录 | 内容 |
| --- | --- |
| `fakes/` | 各跨域端口的确定性 Fake 实现 |
| `seeds/` | 双租户、三角色、V1/V2 版本种子 |
| `tests/` | Fake 与真实端口的契约一致性、种子不变量 |

## 2. Fake 清单与对应端口

| Fake 文件 | 实现的端口 | 典型行为 |
| --- | --- | --- |
| `fakes/authz.py` | `AuthzPort` | 按预置授权矩阵放行/拒绝，可切换租户与角色 |
| `fakes/model_provider.py` | `ModelProviderPort` | 固定分片、固定向量、固定评分；可注入超时/限流/鉴权/维度错误 |
| `fakes/content_reader.py` | `ContentReader` | 返回预置切片与 `SourceRef` |
| `fakes/quality.py` | `PageQualityPort` | 按页号返回 `pass` / `fallback` / `skip_blank` / `reject` |
| `fakes/vision.py` | `VisionPort` | 返回结构化候选；可注入失败 |
| `fakes/runs.py` | `RunPort` | 内存运行记录，可断言四终态与审计事件 |

**要求：** 每个 Fake 必须与 `contracts/ports.py` 的签名一致；行为确定（同输入同输出），不依赖时间与随机（时间用 `shared/testing/clock.py`）。

## 3. 种子

- `seeds/tenants.py`：双租户；三角色账号（`workspace_admin` / `content_contributor` / `knowledge_user`）；同一用户在两个租户担任不同角色的样例；撤权样例。
- `seeds/documents.py`：V1/V2 两版本文档、切片与页面质量记录。
- `seeds/chat.py`：会话、消息与引用样例。

**不变量：** 种子之间不交叉污染租户；同一知识库在 A/B 不可见；V2 发布后 V1 仅可预览不可检索。

## 4. 单元测试

```powershell
uv run pytest src/pyknora/devtools/tests
```

- `test_fake_port_contracts.py`：用 `isinstance` 结构匹配与签名比对，确保 Fake 与 Protocol 一致。
- `test_seed_invariants.py`：双租户隔离、三角色齐全、跨租户角色差异、版本状态符合预期。

## 5. 生产禁用

- `app/main.py` 与 `worker/app.py` 在 `APP_ENV=production` 时若检测到 devtools 装配，必须启动失败。
- 该行为由 `app/tests/test_app_boot.py` 覆盖。

## 6. 验收标准

- 端口签名变更时，`test_fake_port_contracts.py` 必须失败并提示需要更新的 Fake。
- 种子可在临时 schema 上重复写入且结果一致。
- 生产环境无法通过任何配置加载 `devtools`。
