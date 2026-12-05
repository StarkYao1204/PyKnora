# devtools · 开发与测试支撑（禁止进入生产）

单元测试、本地开发与集成测试用的支撑工具。**生产环境禁止加载**：包在被导入时检查环境（`guard.py`），`APP_ENV` 或 `PYKNORA_ENV` 为 `production` 时直接抛错。

## 1. 内容

| 目录 / 文件 | 内容 |
| --- | --- |
| `guard.py` | 生产环境拦截：`is_production_env`、`assert_devtools_allowed` |
| `fakes/` | 各端口的确定性内存实现：`FakeAuthzPort`、`FakeContentReader`、`FakeIndexWritePort`、`FakeModelConfigPort`、`FakeModelProviderPort`、`FakeRetrievalPort`、`FakeRunPort`，以及共享的内存索引与切片存储（`store.py`）、确定性向量（`vectors.py`）、故障注入（`faults.py`） |
| `compat/` | devtools 内各 Fake 之间共用的类型来源选择（见下节） |
| `seeds/` | 种子数据：`tenants.py`（双工作区、两角色的账号与成员关系，内存 / REST API 两种载入方式）、`fixtures.py`（读取并校验 `test-fixtures/documents` 的清单） |
| `client/` | 异步 REST 测试客户端（自动处理 Cookie、CSRF 轮换与幂等键）与脱敏的调用轨迹记录 |
| `mocks/embeddings.py` | OpenAI 兼容的 Embedding 替身服务（进程内 ASGI 或独立进程） |
| `tests/` | Fake 与端口的一致性、种子不变量、生产禁用、Mock 与客户端的测试 |

## 2. 类型来源选择（compat/）

Fake 需要用到跨模块的数据形状与枚举。`compat/loader.py` 负责决定某个符号取自真实的 `pyknora.contracts` 还是 `compat/` 里的镜像：

- 目前 `identity`、`models`、`runtime`、`knowledge`、`ingestion`、`retrieval` 六组都已采用真实定义（`ADOPTED_REAL_MODULES`）。
- `compat` 的 `dtos.py`、`enums.py`、`errors.py`、`ports.py` 是转发层：对已采纳的模块返回真实的 `contracts` 符号，只有真实定义里找不到的符号才回落到镜像。`clock.py` 的 `FakeClock` 是 devtools 自己的工具，不是镜像。
- 调试开关：`PYKNORA_REAL_CONTRACTS=<模块,模块|all>` 对指定模块强制用真实定义；`PYKNORA_STRICT_CONTRACTS=1` 要求全部来自真实定义，缺失即报错。

## 3. 使用

```powershell
uv run pytest src/pyknora/devtools

# 载入租户种子：内存模式校验不变量，API 模式经 REST 写入
uv run python -m pyknora.devtools.seeds.tenants --mode memory
uv run python -m pyknora.devtools.seeds.tenants --mode api --base-url http://127.0.0.1:8000
```

`import-linter` 禁止 devtools 依赖任何业务模块或 `app`。
