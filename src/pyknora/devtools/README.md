# devtools · 开发与测试支撑（禁止进入生产）

> 归属：组长维护；各期负责测试验证的成员可以改（PR 说明）。
> 使用范围：单元测试、本地开发、契约一致性校验。**生产启动必须拒绝加载本包**
> （`guard.py` 按 `APP_ENV` 拦截）。

## 1. 内容

| 目录 | 内容 |
| --- | --- |
| `compat/` | 契约镜像与来源选择（见下节） |
| `fakes/` | 各跨模块端口的确定性 Fake（含故障注入 `faults.py`、确定性向量 `vectors.py`） |
| `seeds/` | 双租户、三角色、V1/V2 种子（内存 / API 双模式 CLI） |
| `client/` | REST 测试客户端（自动 CSRF 轮换、Cookie、幂等键、脱敏追踪） |
| `mocks/` | Mock Embedding HTTP 服务（ASGI / 独立进程双模式） |
| `tests/` | Fake 与端口一致性、种子不变量、生产禁用 |

## 2. 契约镜像与来源选择（compat/）

`compat/` 里有一份早期整理的契约镜像与端口复写，可作对齐会讨论的参考起点
（不构成约束）。在小组把某模块的契约统一定稿之前，devtools **默认使用镜像**，
不受主干上尚不一致的真实契约影响；定稿后把该模块加进
`loader.py` 的 `ADOPTED_REAL_MODULES` 并删除对应镜像（流程见
[ADR-0002](../../../docs/adr/0002-contract-first.md)）。
调试可用 `PYKNORA_REAL_CONTRACTS=<模块|all>` 临时切换到真实契约，
`PYKNORA_STRICT_CONTRACTS=1` 要求全部来自真实契约、缺失即报错。

## 3. 单元测试

```powershell
uv run pytest src/pyknora/devtools
```
