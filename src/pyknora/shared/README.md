# shared · 共享基础设施（半冻结区）

> 归属：A 维护 `db` / `security` / `web` / `observability` / `storage`，D 维护 `testing`。
> 变更规则：A + D 双人复核；只放基础设施，**禁止放业务规则**。

## 1. 允许与禁止

**允许：**

- 与具体业务无关的引擎、事务、Base、目录、日志、脱敏、分页、幂等、加密、测试时钟与工厂。
- 对第三方库的**一层薄封装**（例如信封加密、游标编解码），使业务域不直接依赖库细节。

**禁止：**

- 任何领域概念：租户、知识库、文档、会话、引用、模型配置的业务判断。
- 跨域编排：不得 import `platform` / `knowledge` / `rag` / `quality` 任何模块。
- 成为第二个 `utils/`：没有明确归属的临时函数不得放入。

判断标准：**如果一段逻辑需要知道"谁是租户/文档是什么状态"，它属于某个域，不属于 shared。**

## 2. 子目录职责与技术栈

| 子目录 | 职责 | 技术栈 | 归属 |
| --- | --- | --- | --- |
| `db/` | 异步引擎与连接池、`DATABASE_URL` 解析、事务封装、声明式 `Base` 与命名约定 | SQLAlchemy 2.x（async）、asyncpg、Alembic | A |
| `security/` | 口令加盐哈希与校验、CSRF 令牌签发与轮换、主密钥版本与 API Key 信封加密 | argon2（或 passlib）、`secrets`、`cryptography`（AES-GCM） | A |
| `observability/` | 结构化日志（`request_id` / `run_id` 字段化）、链路追踪、密钥与正文脱敏 | `structlog`（或标准 logging + JSON formatter）、OpenTelemetry | A |
| `storage/` | 私有原件卷读写、租户/版本目录、安全路径校验、原件 `sha256` | 标准库 `pathlib` / `hashlib` | A |
| `web/` | 幂等键与请求指纹、游标分页编解码、`DomainError` → HTTP/SSE 映射 | FastAPI 依赖、标准库 `hmac` / `base64` | A |
| `testing/` | 可控时钟、双租户/文档/消息工厂、端口 Fake 公共基类 | pytest 夹具、`datetime` 可控时钟 | D |

## 3. 关键约定

- **迁移入口唯一**：`migrations/env.py` 汇总各域 `models.py` 的 metadata；`shared/db/base.py` 只定义命名约定与 `Base`，不定义表。
- **事务边界**：一个 HTTP 请求或一个 Worker 任务一个事务；跨域端口调用共享同一连接（`transaction.py`），保证同事务内一致。
- **脱敏先于落盘**：`observability/redaction.py` 的规则必须先于任何日志/审计写入执行；密钥、正文、Cookie 不得出现在日志中。
- **路径安全**：`storage/volume.py` 解析后必须校验结果仍位于租户根目录内，拒绝 `..` 与符号链接越界。

## 4. 单元测试

```powershell
uv run pytest src/pyknora/shared
```

| 子目录 | 测试重点 |
| --- | --- |
| `db/tests` | 事务提交/回滚、连接隔离、命名约定生效 |
| `security/tests` | 哈希不可逆与恒定时间校验、CSRF 轮换/过期、密钥版本轮换与旧文解密 |
| `observability/tests` | 敏感字段不落日志（断言序列化结果不含密钥/正文/Cookie） |
| `storage/tests` | 路径越界拒绝、暂存目录回收、哈希一致 |
| `web/tests` | 409/403/410 映射、幂等键重放、游标编解码往返 |
| `testing/tests` | 时钟推进、工厂不变量（双租户隔离、角色齐全） |
| `tests/` | 跨能力冒烟：一个事务里同时用 db + security + web 不产生耦合 |

**验收标准：** 全部测试不依赖外部网络与真实数据库（用临时 schema 或内存替身）；`import-linter` 无 shared → 业务域的边。

## 5. 分阶段交付

| 阶段 | 内容 |
| --- | --- |
| D01–D03 | `testing`（时钟、工厂、Fake 基类）、`db`（Base/引擎）、`security` 骨架 |
| D04–D11 | 各域按需补齐 `web`（分页/幂等/错误映射）、`storage`、`observability` |
| D12–D24 | 联调期只做缺陷修复与性能参数调整（连接池、日志采样） |
| D25–D27 | 冻结 API；发布候选版本只允许修复性变更 |
