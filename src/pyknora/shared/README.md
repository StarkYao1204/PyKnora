# shared · 共享基础设施

> 归属：组长维护。业务模块需要新增能力时提 PR 说明动机，组长复核合入。
> 只放基础设施，**禁止放业务规则**。

## 1. 允许与禁止

**允许：**

- 与具体业务无关的引擎、事务、Base、日志、脱敏、分页、幂等、加密、请求 ID、
  通用 FastAPI 依赖（登录身份 / 授权上下文 / CSRF / 分页）。
- 对第三方库的**一层薄封装**（例如信封加密、游标编解码），使业务模块不直接依赖库细节。

**禁止：**

- 任何领域概念：租户、知识库、文档、会话、引用、模型配置的业务判断。
- 跨模块编排：不得 import `pyknora.modules` / `pyknora.app`（import-linter 强制）。
- 成为第二个 `utils/`：没有明确归属的临时函数不得放入。

判断标准：**如果一段逻辑需要知道"谁是租户/文档是什么状态"，它属于某个模块，
不属于 shared。**

## 2. 子目录职责

| 子目录 | 职责 |
| --- | --- |
| `db/` | 异步引擎与连接池、事务封装、`Base` 与命名约定、`metadata.py`（自动汇总各模块表定义，供迁移与建表） |
| `security/` | 口令加盐哈希、CSRF 令牌签发与轮换、主密钥版本与 API Key 信封加密 |
| `observability/` | 结构化日志（request_id / run_id 字段化）、链路追踪、密钥与正文脱敏 |
| `web/` | 请求 ID（`request_context.py`）、通用依赖（`dependencies.py`：登录身份 / 授权上下文 / CSRF / 分页）、`DomainError` → HTTP 映射、幂等键、游标分页 |

`storage/`（私有原件卷）与 `testing/`（时钟、工厂）将在对应模块开工时按需重建。

## 3. 关键约定

- **迁移入口唯一**：`migrations/env.py` 调 `shared/db/metadata.py` 的
  `import_module_tables()` 自动汇总各模块的表；`base.py` 只定义命名约定与 `Base`。
- **事务边界**：一个 HTTP 请求或一个 Worker 任务一个事务；跨模块端口调用共享
  同一连接（`transaction.py`）。
- **脱敏先于落盘**：`observability/redaction.py` 的规则先于任何日志/审计写入执行。
- **通用依赖不下沉业务**：`web/dependencies.py` 只通过 `contracts` 的类型与协议
  （如 `AuthzPort`、`SessionResolver`）拿服务实例，不 import 任何模块。

## 4. 单元测试

```powershell
uv run pytest src/pyknora/shared
```

验收标准：全部测试不依赖外部网络与真实数据库；`uv run lint-imports`
无 shared → 业务模块的边。
