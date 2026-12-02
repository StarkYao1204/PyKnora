# devtools · 开发与测试支撑（禁止进入生产）

> 归属：D 域 · 负责人 D
> 使用范围：单元测试、本地开发、契约一致性校验。**生产启动必须拒绝加载本包。**

## 1. 内容

| 目录 | 内容 |
| --- | --- |
| `fakes/` | 各跨域端口的确定性 Fake |
| `seeds/` | 双租户、三角色、V1/V2 种子 |
| `tests/` | Fake 与端口一致性、种子不变量 |

## 2. Fake 与端口

| Fake | 端口 | 行为 |
| --- | --- | --- |
| `fakes/authz.py` | `AuthzPort` | 预置授权矩阵；可切换租户与角色（`WORKSPACE_ADMIN/CONTRIBUTOR/KNOWLEDGE_USER`） |
| `fakes/model_provider.py` | `ModelProviderPort` | 固定分片/向量/评分；注入超时、限流、鉴权、维度错误 |
| `fakes/content_reader.py` | `ContentReader` | `active_scope` 与 `get_excerpt` 预置数据 |
| `fakes/quality.py` | `PageQualityPort` | 返回 `PASS/FALLBACK/SKIP_BLANK/REJECT` |
| `fakes/vision.py` | `VisionPort` | `recognize` 返回 `PageCandidate`；可注入失败 |
| `fakes/runs.py` | `RunPort` | 内存运行记录，断言四终态与审计 |

要求：签名与 `contracts/ports.py` 一致；同输入同输出；时间用 `shared/testing/clock.py`。

## 3. 种子

- `seeds/tenants.py`：双租户 A/B；三角色账号；同一用户在 A 为 `WORKSPACE_ADMIN`、在 B 为 `KNOWLEDGE_USER`；撤权样例。
- `seeds/documents.py`：V1/V2 版本、切片、`page_quality_records` 样例。
- `seeds/chat.py`：会话、消息（`answer_kind`）、引用。

不变量：租户不交叉；同一知识库 A/B 不可见；V2 发布后 V1 仅可预览不可检索。

## 4. 单元测试

```powershell
uv run pytest src/pyknora/devtools/tests
```

- `test_fake_port_contracts.py`：结构匹配 + 签名比对。
- `test_seed_invariants.py`：双租户隔离、三角色齐全、跨租户角色差异、`VersionStatus` 合法。

## 5. 生产禁用

- `APP_ENV=production` 时若装配到 devtools，`app/main.py` 与 `worker/app.py` 必须启动失败。
- 由 `app/tests/test_app_boot.py` 覆盖。

## 6. 验收标准

- 端口签名变更时 Fake 测试失败并提示更新。
- 种子可在临时 schema 重复写入且结果一致。
- 生产环境无法加载 devtools。
