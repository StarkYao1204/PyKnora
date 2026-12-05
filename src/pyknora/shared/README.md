# shared · 共享基础设施

与具体业务无关的基础设施。只放通用能力，**不放业务规则**。

## 1. 允许与禁止

**允许**

- 与业务无关的引擎、连接池、事务、声明式 Base、日志、脱敏、分页、加密、请求 ID、心跳。
- 对第三方库的一层薄封装（信封加密、游标编解码等），让业务模块不直接依赖库细节。
- 通用的 FastAPI 依赖（登录身份、授权上下文、CSRF、分页），只通过 `contracts` 的类型拿服务实例。

**禁止**

- 任何领域概念：租户、知识库、文档、会话、引用、模型配置的业务判断。
- 引用 `pyknora.modules` 或 `pyknora.app`（`import-linter` 强制）。
- 成为第二个 `utils/`：没有明确归属的临时函数不要放进来。

判断标准：一段逻辑如果需要知道「谁是租户 / 文档处于什么状态」，它属于某个业务模块，不属于 shared。

## 2. 目录职责

| 路径 | 职责 |
| --- | --- |
| `db/engine.py` | 异步引擎与连接池、会话工厂、`session_scope` |
| `db/base.py` | `Base` 与约束命名约定 |
| `db/metadata.py` | 自动汇总各模块名为 `models` 的表定义，供 Alembic 与测试建表使用 |
| `db/transaction.py` | 跨端口共享同一事务连接的封装 |
| `security/passwords.py` | argon2id 口令哈希与校验 |
| `security/csrf.py` | CSRF 令牌生成与常量时间比较 |
| `security/envelope.py` | 主密钥派生、API Key 的 AES-GCM 信封加解密（带密钥版本） |
| `observability/logging.py` | 结构化日志装配 |
| `observability/redaction.py` | 日志字段脱敏：密钥 / 令牌整值替换，正文类字段只留长度 |
| `observability/tracing.py` | `request_id` / `run_id` 的上下文传播 |
| `web/request_context.py` | 请求 ID 的解析（只采信合法 UUID） |
| `web/dependencies.py` | 通用依赖：设置、登录身份、授权上下文、管理员校验、CSRF、分页 |
| `web/errors.py` | `DomainError` 的便捷构造器 |
| `web/idempotency.py` | 幂等键与请求体指纹 |
| `web/pagination.py` | 游标编解码、keyset 游标（时间 + 主键）、分页参数规范化；非法游标抛 400 |
| `heartbeat.py` | 长阶段执行期间定时回写心跳的通用封装 |

## 3. 关键约定

- **迁移入口唯一**：`migrations/env.py` 调用 `db/metadata.py` 的 `import_module_tables()` 汇总各模块的表；`base.py` 只定义命名约定与 `Base`。
- **通用依赖不下沉业务**：`web/dependencies.py` 只通过 `contracts` 的类型与协议（`AuthzPort`、`SessionResolver` 等）拿服务实例。
- **脱敏先于落盘**：`redaction.py` 的规则在结构化日志渲染前执行。
- **心跳是旁路**：`heartbeat.py` 里回写失败只记日志，不影响主任务；主任务被取消时同步取消正在执行的调用。

## 4. 测试

```powershell
uv run pytest src/pyknora/shared
```

全部测试不依赖外部网络与真实数据库；`uv run lint-imports` 保证没有 shared → 业务模块的依赖。
