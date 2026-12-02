# platform · A 域（M1 身份租户 / M2 模型配置 / M7 运行控制）

> 负责人：**A · 平台**
> 写入范围：`src/pyknora/platform/**`、`src/pyknora/app/**`、`src/pyknora/shared/db|security|web|observability|storage/**`、`docker/**`、`scripts/**`、`migrations` 编号 `0001–0099`
> **接口与字段以 `01-统一接口契约.md`、`02-统一数据与字段规范.md` 为准。**

## 1. 边界

**负责：**

- 登录、服务端会话、CSRF、口令校验。
- 工作区、成员、三角色（`WORKSPACE_ADMIN` / `CONTRIBUTOR` / `KNOWLEDGE_USER`，简称 ADM/CON/USE）、库级授权（`READ/WRITE/MANAGE`）。
- 三类模型配置的版本化、信封加密、真实探测与启用（`DRAFT → ACTIVE`，`RETIRED`）。
- 运行记录与审计：执行预算、唯一终态（`COMPLETED` / `CANCELLED` / `FAILED` / `TIMEOUT`）、取消意图（`LISTEN/NOTIFY` + 补读）、审计字段白名单。
- 受控运维：建号、建租户、工作区清理、Embedding 受控迁移。
- 应用装配：FastAPI 工厂、依赖注入、路由汇总、错误映射、健康探针。

**不负责：** 文档解析与入库（B）、检索与生成（C）、识别质量与评测（D）。

## 2. 切片

| 切片 | 目录 | 职责 |
| --- | --- | --- |
| identity | `platform/identity/` | `/auth/*`、服务端会话与 CSRF |
| tenancy | `platform/tenancy/` | 工作区、成员、三角色、库授权 |
| model_config | `platform/model_config/` | 配置版本、加密、探测、启用 |
| runtime_control | `platform/runtime_control/` | 运行终态、限额、取消、审计 |
| ops | `platform/ops/` | 建号、建租户、工作区清理、Embedding 迁移 |
| adapters | `platform/adapters/` | 对外端口实现 |

## 3. 端口

**提供：**

| 端口 | 实现 | 调用方 | 方法 |
| --- | --- | --- | --- |
| `AuthzPort` | `adapters/authz.py` | B、C | `resolve`、`require_kbs`、`recheck_actor`、`grant_creator` |
| `ModelConfigPort` | `adapters/model_config.py` | B、C | `get_runtime` |
| `RunPort` | `adapters/run.py` | B、C | `start`、`finish`、`cancel_requested`、`audit` |

**消费：**

| 端口 | 实现方 | 用途 |
| --- | --- | --- |
| `KnowledgeScopePort` | B | `find_active_kbs`，校验库有效性 |
| `ChatScopePort` | C | `assert_owner`，取消时校验会话归属 |
| `ContentMaintenance` | B | `schedule_workspace_cleanup` |
| `ModelProviderPort` | C | `probe` 三类真实探测 |

## 4. 数据归属

| 表 | 说明 | 迁移号段 |
| --- | --- | --- |
| `users` | 账号（`password_hash`） | `0001–0099` |
| `workspaces` | 工作区；`deleted_at` 立即阻断访问 | `0001–0099` |
| `workspace_members` | `(workspace_id, user_id)` 唯一；`role`、`can_create_kb` | `0001–0099` |
| `kb_access` | `(workspace_id, kb_id, user_id)` 唯一；`level` | `0001–0099` |
| `auth_sessions` | `token_hash`、`expires_at`、`revoked_at` | `0001–0099` |
| `model_configs` | `(workspace_id, model_type, config_version)` 唯一；密文与密钥版本 | `0001–0099` |
| `runs` | `RunView` + `cancel_requested_at` | `0001–0099` |
| `audit_events` | 字段白名单 | `0001–0099` |

跨域只存 ID，不做外键；`workspace_id` 是租户隔离键。

## 5. 接口规范

基础路径 `/api/v1`；`W = /workspaces/{workspace_id}`；`S = W/chat-sessions/{session_id}`。

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/health/live`、`/health/ready` | 公开 | `HealthView`；ready 未就绪 503 |
| GET | `/auth/csrf` | 公开 | `CsrfView` |
| POST | `/auth/login` | 公开 + CSRF | `SessionView` + Cookie `__Host-pyknora_session` |
| POST | `/auth/logout` | 已登录 | `Ack`；服务端会话失效 |
| GET | `/auth/me` | 已登录 | `UserView` |
| GET | `/workspaces` | 已登录 | `Page<WorkspaceView>` |
| GET | `W` | 成员 | `WorkspaceView`；切租户重算权限 |
| GET/POST | `W/members` | ADM | 列表/添加 |
| PATCH/DELETE | `W/members/{user_id}` | ADM | 改角色/移除；立即生效 |
| GET/PUT/DELETE | `K/grants...` | ADM | 库授权（`K = W/knowledge-bases/{kb_id}`） |
| GET | `W/model-configs` | ADM | `ModelConfigSlotsView` |
| GET/POST | `W/model-configs/{model_type}/versions` | ADM | 列表/新草稿 |
| GET/DELETE | `.../versions/{model_config_id}` | ADM | 详情/撤销（生效中不可撤销） |
| POST | `.../probe` | ADM | `ProbeResult`，绑定指纹 |
| POST | `.../activation` | ADM | 探测成功才可启用 |
| GET | `W/runs/{run_id}` | ADM 或本人发起者 | `RunView` |
| GET | `W/audit-events` | ADM | `Page<AuditEventView>` |
| POST | `S/runs/{run_id}/cancellation` | 会话本人 | RUNNING 202 / 已终态 200 |

## 6. 技术栈

- FastAPI + Pydantic v2 + Uvicorn；HTTPS REST/SSE。
- SQLAlchemy 2.x（async）+ asyncpg；Alembic；服务端会话存 PostgreSQL。
- 口令加盐哈希；Cookie `HttpOnly; Secure; SameSite=Lax`；CSRF 双提交；AES-GCM 信封加密（主密钥只读挂载，按 `key_version`）。
- 取消：`LISTEN/NOTIFY`（载荷只有 `run_id`）+ 启动补读 + 短间隔检查。
- 测试：pytest + `devtools/fakes` + 临时 schema。

## 7. 任务

| JobType | 说明 |
| --- | --- |
| `CLEANUP_WORKSPACE` | 按保留策略清理工作区（经 B 的级联清理） |

任务载荷 `JobPayloadV1`；业务记录与入队同事务。

## 8. 单元测试

```powershell
make test-platform
# 等价于：uv run pytest src/pyknora/platform
```

| 测试 | 覆盖 |
| --- | --- |
| `identity/tests/test_login.py` | 登录、失败、禁用、会话建立、CSRF 获取 |
| `identity/tests/test_session_csrf.py` | 轮换、过期、缺失令牌拒绝、登出失效 |
| `tenancy/tests/test_membership.py` | 角色变更、同人跨租户不同角色、撤权即时生效 |
| `tenancy/tests/test_kb_grants.py` | `READ/WRITE/MANAGE` 矩阵、跨租户 403 |
| `model_config/tests/test_config_versions.py` | 版本、掩码、密文、`DRAFT/ACTIVE/RETIRED` |
| `model_config/tests/test_probe_activation.py` | 探测失败不可启用、指纹不匹配、双租户隔离 |
| `runtime_control/tests/test_run_terminal_state.py` | 四终态唯一、竞态、超限 |
| `runtime_control/tests/test_cancel_notify.py` | 丢通知补读、重复取消幂等 |
| `tests/test_cross_slice_permissions.py` | ADM/CON/USE × 操作矩阵 |

## 9. 分阶段交付

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| 阶段 1 | `A-01`：环境、迁移入口、契约 | 四人可启动；空库可迁移 |
| 阶段 2 | `A-02`：登录/租户/成员/授权 | 角色与撤权用例绿 |
| 阶段 2 | `A-03`：配置/加密/探测/启用 | 掩码与启用规则绿 |
| 阶段 3 | `A-04`：运行/限额/取消/审计 | 终态与取消绿 |
| 阶段 3 | `A-05`：双租户三类模型连通回归 | 真实探测记录 |
| 阶段 3–4 | `A-06`：Compose/Nginx/备份 | 经 Nginx 全链路 |
| 阶段 4 | `A-07`：跨租户专项与故障演练 | 拦截与终态证据 |
| 阶段 5 | `A-08`：候选部署与安全复验 | 七项门禁中 A 部分 |

## 10. 验收标准

- s01 跨租户隔离、s06 取消/限额/终态、s07 双租户探测隔离通过。
- `AC-09.1/09.2`：点击停止后 1 秒内停止新增、保留已输出、`CANCELLED`、后台终止。
- 跨租户直读统一 403；同租户缺失 404；CSRF 缺失 403。
- 密钥不入库明文、不入日志、不回显。
- `import-linter` 无 platform → 其他域 import；`make lint` 通过。

## PRD 追踪

| 任务 | PRD | 场景 |
| --- | --- | --- |
| `A-01` | 支撑 `FR-001`~`FR-008` 的契约与验收基线 | — |
| `A-02` | `FR-001`、`US-01`、`AC-01.1`~`01.3`、`AC-02` | s01 |
| `A-03` | `FR-002`、`US-10`、`AC-10.1`~`10.3`、`AC-P0-05` | s07 |
| `A-04` | `FR-008`、`US-09`、`AC-09.2`、`AC-10.4` | s06 |
| `A-05` | `FR-002`、`AC-10.3`、`AC-P0-05` | s07 |
| `A-06` | §7.2 安全/可用性；`AC-01` 全链路 | s01 |
| `A-07` | `FR-001`、`AC-01.1`~`01.3`、`AC-02` | s01、s06 |
| `A-08` | §8.1；`AC-02`、`AC-09.2` | 发布门禁 |
