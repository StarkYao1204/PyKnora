# platform · A 域（M1 身份租户 / M2 模型配置 / M7 运行控制）

> 负责人：**A · 平台**
> 写入范围：`src/pyknora/platform/**`、`src/pyknora/app/**`、`src/pyknora/shared/db|security|web|observability|storage/**`、`docker/**`、`scripts/**`、`migrations` 编号 `0001–0099`
> 复核人：A 主笔，D 复核共享层与 CI，B/C 复核契约

## 1. 边界

**负责：**

- 登录、会话、CSRF、口令校验；工作区、成员、三角色（`workspace_admin` / `content_contributor` / `knowledge_user`）与知识库级授权。
- 三类模型配置（聊天 / Embedding / Rerank）的版本化、信封加密、真实探测与启用。
- 运行记录：执行预算、唯一终态（`COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT`）、取消意图（`LISTEN/NOTIFY` + 补读）、审计。
- 受控运维：建号、建租户、工作区清理与保留策略。
- 应用装配：FastAPI 工厂、依赖注入、路由汇总、错误映射、健康探针。

**不负责：** 文档解析与入库（B）、检索与生成（C）、识别质量与评测（D）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| identity | `platform/identity/` | `/auth/*`、服务端会话与 CSRF |
| tenancy | `platform/tenancy/` | 工作区、成员、三角色、库级授权 |
| model_config | `platform/model_config/` | 配置版本、加密、探测、启用 |
| runtime_control | `platform/runtime_control/` | 运行终态、限额、取消、审计 |
| ops | `platform/ops/` | 建号、建租户、工作区清理、Embedding 受控迁移 |
| adapters | `platform/adapters/` | 对外端口实现 |

## 3. 端口

**提供：**

| 端口 | 实现 | 调用方 |
| --- | --- | --- |
| `AuthzPort` | `adapters/authz.py` | B、C |
| `ModelConfigPort` | `adapters/model_config.py` | B、C |
| `RunPort` | `adapters/run.py` | C（B 可选） |

**消费：**

| 端口 | 实现方 | 用途 |
| --- | --- | --- |
| `ContentMaintenance` | B | 覆盖更新/删除知识库时的内容侧维护 |
| `ModelProviderPort` | C | `stream_chat` / `embed_texts` / `rerank` / `probe` 真实探测 |
| `ChatScopePort` | C | 会话与可访问知识库范围校验 |

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `users`、`auth_sessions` | 账号与服务端会话 | `0001–0099` |
| `workspaces`、`workspace_members`、`kb_access` | 租户、成员、库授权 | `0001–0099` |
| `workspace_model_configs` | 按 `(workspace_id, model_type, version)` 的加密配置 | `0001–0099` |
| `runs`、`execution_audits` | 运行状态与脱敏审计 | `0001–0099` |

跨域只存 ID（如 `knowledge_base_id`），不做外键；归属校验经 `AuthzPort`。`Workspace.id` 是租户隔离键。

## 5. 接口规范

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/auth/login` | 建立服务端会话 + 下发 CSRF |
| `POST` | `/auth/logout` | 注销并使服务端会话失效 |
| `GET` | `/auth/me` | 当前租户、角色与资源范围 |
| `GET` | `/workspaces` | 已加入的租户 |
| `POST/DELETE` | `/workspaces/{ws_id}/members` | 增删成员（管理员） |
| `PUT` | `/workspaces/{ws_id}/kb-access` | 设置知识库级授权 |
| `GET/POST` | `/model-configs` | 列表/创建版本（响应掩码） |
| `POST` | `/model-configs/{id}/probe` | 真实探测并记录指纹 |
| `POST` | `/model-configs/{id}/activate` | 启用（探测通过且版本匹配） |
| `GET` | `/runs`、`/runs/{id}` | 运行列表与详情 |
| `POST` | `/runs/{id}/cancel` | 取消意图（幂等，1 秒内生效） |
| `GET` | `/audit-events` | 审计查询（字段白名单 + 二次脱敏） |

## 6. 技术栈

- Web：FastAPI + Pydantic v2 + Uvicorn；HTTPS 下提供 REST/SSE。
- 持久化：SQLAlchemy 2.x（async）+ asyncpg；Alembic；**服务端会话存 PostgreSQL**（非 JWT）。
- 安全：加盐口令哈希（argon2）；`HttpOnly` / `Secure` / `SameSite` Cookie；CSRF 双提交；AES-GCM 信封加密（主密钥只读挂载，按 `key_version`）。
- 取消：PostgreSQL `LISTEN` / `NOTIFY` + 启动补读 + 短间隔检查。
- 测试：pytest + `devtools/fakes` + 本域临时 schema。

## 7. 任务（Worker）

- `platform.cleanup_workspace`：按保留策略清理工作区（软删 + 异步回收原件）。
- `platform.expire_sessions`：过期会话清理。
- 任务载荷统一 `JobPayloadV1`；业务记录与任务同事务入队。

## 8. 单元测试

```powershell
make test-platform
# 等价于：uv run pytest src/pyknora/platform
```

| 测试 | 覆盖 |
| --- | --- |
| `identity/tests/test_login.py` | 成功、口令错误、禁用账号、会话建立 |
| `identity/tests/test_session_csrf.py` | CSRF 轮换、过期、缺失/错误令牌拒绝、登出后失效 |
| `tenancy/tests/test_membership.py` | 角色变更、跨租户不可见、同一用户跨租户角色不同 |
| `tenancy/tests/test_kb_grants.py` | 撤权立即生效、越权读写拒绝 |
| `model_config/tests/test_config_versions.py` | 版本、掩码、密文列、密钥版本轮换 |
| `model_config/tests/test_probe_activation.py` | 探测失败不可启用、指纹不匹配拦截、双租户隔离、维度/评分校验 |
| `runtime_control/tests/test_run_terminal_state.py` | 终态唯一（含 `TIMEOUT`）、竞态、超限 |
| `runtime_control/tests/test_cancel_notify.py` | 通知丢失后的补读、重复取消幂等 |
| `tests/test_cross_slice_permissions.py` | 角色 × 操作权限矩阵 |

所有单测不启动 B/C/D，不连真实模型；`ModelProviderPort` 用 Fake。

## 9. 分阶段交付

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| D01–D03 | 契约参与冻结；`shared/db|security|web` 骨架；Fake 端口 | 契约测试绿 |
| D04–D07 | identity + tenancy（第一波） | 登录/角色/授权单测绿 |
| D08–D10 | model_config + 三类探测 | 掩码与启用规则绿 |
| D11 | runtime_control + 审计 | 终态/取消单测绿 |
| D12–D24 | 接入 `app/` 与真实依赖，点亮 s01/s06/s07 | 场景通过 |
| D25–D27 | 发布门禁复验 | 七项门槛证据 |

## 10. 验收标准

- s01 跨租户隔离、s06 取消/限额/唯一终态、s07 双租户探测隔离全部通过。
- `AC-09.1/09.2`：点击停止后 **1 秒内**停止新增、保留已输出、状态 `CANCELLED`、后台生成终止。
- 登录失败不泄露账号是否存在；CSRF 缺失一律 403；异工作区直读 403（`AC-01.3`）。
- 模型密钥在数据库、日志、响应中均不可明文获取；失败配置不可启用为默认模型。
- 运行终态唯一且不可回退；完成/取消/超时竞态只有一次终结生效。
- `import-linter` 无 platform → 其他域的 import；`make lint` 通过。
